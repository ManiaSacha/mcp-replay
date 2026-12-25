"""`redact`: scrub sensitive values from a recording by key name or regex.

Writes a new file; the original is never modified.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections import Counter
from typing import Any

from mcp_replay.matching import REDACTED
from mcp_replay.recording import Entry, Header, RecordingWriter, read_recording


def _norm(name: str) -> str:
    """Key names compare case-insensitively, with '-' and '_' equivalent."""
    return name.strip("-").lower().replace("-", "_")


class Redactor:
    def __init__(self, keys: list[str], patterns: list[str]) -> None:
        self.keys = {_norm(k): k for k in keys}
        self.patterns = [(f"pattern#{i}", re.compile(p)) for i, p in enumerate(patterns, 1)]
        self.counts: Counter[str] = Counter()

    def text(self, s: str) -> str:
        for label, rx in self.patterns:
            s, n = rx.subn(REDACTED, s)
            self.counts[label] += n
        return s

    def value(self, v: Any) -> Any:
        if isinstance(v, dict):
            out = {}
            for k, item in v.items():
                if _norm(k) in self.keys:
                    out[k] = REDACTED
                    self.counts[self.keys[_norm(k)]] += 1
                else:
                    out[k] = self.value(item)
            return out
        if isinstance(v, list):
            return [self.value(item) for item in v]
        if isinstance(v, str):
            return self.text(self._embedded_json(v))
        return v

    def _embedded_json(self, s: str) -> str:
        """Apply key rules inside strings that hold JSON, as MCP tool results often do."""
        if not self.keys or s.lstrip()[:1] not in ("{", "["):
            return s
        try:
            inner = json.loads(s)
        except ValueError:
            return s
        before = sum(self.counts[k] for k in self.keys.values())
        redacted = self.value(inner)
        if sum(self.counts[k] for k in self.keys.values()) == before:
            return s  # nothing matched: keep the original text byte-for-byte
        return json.dumps(redacted, ensure_ascii=False)

    def command(self, argv: list[str]) -> list[str]:
        """Redact `--key value`, `--key=value` and `key=value` arguments, then patterns."""
        out: list[str] = []
        redact_next = False
        for arg in argv:
            if redact_next:
                out.append(REDACTED)
                redact_next = False
                continue
            name, eq, _ = arg.partition("=")
            if _norm(name) in self.keys and (eq or arg.startswith("-")):
                self.counts[self.keys[_norm(name)]] += 1
                if eq:
                    out.append(f"{name}={REDACTED}")
                    continue
                redact_next = True
            out.append(self.text(arg))
        return out

    def entry(self, e: Entry) -> Entry:
        if e.raw is not None:
            return Entry(e.t, e.dir, raw=self.text(e.raw))
        return Entry(e.t, e.dir, msg=self.value(e.msg))


def redact_file(src: str, dst: str, keys: list[str], patterns: list[str]) -> Counter[str]:
    """Write a redacted copy of src to dst atomically. Raises ValueError on misuse."""
    if not keys and not patterns:
        raise ValueError("nothing to redact: give at least one --key or --pattern")
    same = os.path.realpath(src) == os.path.realpath(dst) or (
        os.path.exists(src) and os.path.exists(dst) and os.path.samefile(src, dst))
    if same:
        raise ValueError("output must differ from the input: originals are never modified")
    try:
        redactor = Redactor(keys, patterns)
    except re.error as e:
        raise ValueError(f"invalid --pattern: {e}") from e
    header, entries = read_recording(src)
    clean = Header(command=redactor.command(header.command), recorded_at=header.recorded_at)
    fd, tmp = tempfile.mkstemp(prefix=".mcp-replay-", suffix=".tmp",
                               dir=os.path.dirname(os.path.abspath(dst)))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            writer = RecordingWriter(f, clean)
            for e in entries:
                writer.write(redactor.entry(e))
        os.replace(tmp, dst)
    except BaseException:
        os.unlink(tmp)
        raise
    return redactor.counts
