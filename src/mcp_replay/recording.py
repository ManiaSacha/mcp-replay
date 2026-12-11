"""The recording file format: one JSON object per line, after a versioned header.

    {"mcp_replay": 1, "command": [...], "recorded_at": "..."}
    {"t": 0.0012, "dir": "c2s", "msg": {...}}
    {"t": 0.0310, "dir": "s2c", "raw": "not json"}

This is the only module that knows the on-disk layout.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import IO, Any

FORMAT_VERSION = 1
DIRECTIONS = ("c2s", "s2c")


class RecordingError(ValueError):
    """A recording file is missing, malformed or of an unsupported version."""


@dataclass
class Header:
    command: list[str]
    recorded_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    version: int = FORMAT_VERSION

    def to_json(self) -> dict[str, Any]:
        return {"mcp_replay": self.version, "command": self.command, "recorded_at": self.recorded_at}


@dataclass
class Entry:
    t: float
    dir: str
    msg: Any = None
    raw: str | None = None  # set instead of msg when the wire line was not valid JSON

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"t": self.t, "dir": self.dir}
        if self.raw is not None:
            out["raw"] = self.raw
        else:
            out["msg"] = self.msg
        return out


def entry_from_wire(t: float, direction: str, line: bytes) -> Entry:
    """Build an entry from one line as it crossed the wire. Never raises on bad data."""
    text = line.decode("utf-8", errors="replace").rstrip("\r\n")
    try:
        return Entry(round(t, 6), direction, msg=json.loads(text))
    except ValueError:
        return Entry(round(t, 6), direction, raw=text)


def _dump(obj: dict[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False) + "\n"


class RecordingWriter:
    """Writes a recording line by line, flushing each so a crash leaves a valid file."""

    def __init__(self, stream: IO[str], header: Header) -> None:
        self._stream = stream
        self._stream.write(_dump(header.to_json()))
        self._stream.flush()

    def write(self, entry: Entry) -> None:
        self._stream.write(_dump(entry.to_json()))
        self._stream.flush()


def write_recording(path: str | os.PathLike[str], header: Header, entries: list[Entry]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        writer = RecordingWriter(f, header)
        for entry in entries:
            writer.write(entry)


def _parse_header(obj: Any, where: str) -> Header:
    if not isinstance(obj, dict) or "mcp_replay" not in obj:
        raise RecordingError(f"{where}: missing mcp-replay header (is this a recording file?)")
    version = obj["mcp_replay"]
    if version != FORMAT_VERSION:
        raise RecordingError(
            f"{where}: unsupported recording format version {version!r} "
            f"(this mcp-replay reads version {FORMAT_VERSION})"
        )
    command = obj.get("command")
    if not isinstance(command, list) or not all(isinstance(a, str) for a in command):
        raise RecordingError(f"{where}: header 'command' must be a list of strings")
    return Header(command=command, recorded_at=str(obj.get("recorded_at", "")), version=version)


def _parse_entry(obj: Any, where: str) -> Entry:
    if not isinstance(obj, dict):
        raise RecordingError(f"{where}: expected a JSON object, got {type(obj).__name__}")
    t, direction = obj.get("t"), obj.get("dir")
    if not isinstance(t, (int, float)) or isinstance(t, bool):
        raise RecordingError(f"{where}: 't' must be a number")
    if direction not in DIRECTIONS:
        raise RecordingError(f"{where}: 'dir' must be 'c2s' or 's2c', got {direction!r}")
    has_msg, has_raw = "msg" in obj, "raw" in obj
    if has_msg == has_raw:
        raise RecordingError(f"{where}: entry must have exactly one of 'msg' or 'raw'")
    if has_raw and not isinstance(obj["raw"], str):
        raise RecordingError(f"{where}: 'raw' must be a string")
    return Entry(float(t), direction, msg=obj.get("msg"), raw=obj.get("raw"))


def read_recording(path: str | os.PathLike[str]) -> tuple[Header, list[Entry]]:
    """Read and validate a recording. Errors name the file and line number."""
    name = os.fspath(path)
    try:
        f = open(path, encoding="utf-8")
    except OSError as e:
        raise RecordingError(f"{name}: cannot open recording: {e.strerror}") from e
    header: Header | None = None
    entries: list[Entry] = []
    with f:
        for lineno, line in enumerate(f, start=1):
            if not line.strip():
                continue
            where = f"{name}:{lineno}"
            try:
                obj = json.loads(line)
            except ValueError as e:
                raise RecordingError(f"{where}: invalid JSON: {e}") from e
            if header is None:
                header = _parse_header(obj, where)
            else:
                entries.append(_parse_entry(obj, where))
    if header is None:
        raise RecordingError(f"{name}: empty file, missing mcp-replay header")
    return header, entries
