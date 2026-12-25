"""`inspect`: a human-readable summary of a recording."""

from __future__ import annotations

import re
import shlex
from collections import Counter
from typing import Any

from mcp_replay.matching import Exchange, build_exchanges
from mcp_replay.recording import Entry, Header


_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def printable(text: str) -> str:
    """Neutralize terminal control characters (escape sequences) from recorded data."""
    return _CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}", text)


def _first_line(text: Any, limit: int = 70) -> str:
    line = str(text or "").strip().splitlines()[0] if str(text or "").strip() else ""
    return line if len(line) <= limit else line[: limit - 3] + "..."


def _table(counts: Counter[str], indent: str = "  ") -> list[str]:
    if not counts:
        return [f"{indent}(none)"]
    width = max(len(k) for k in counts)
    return [f"{indent}{k.ljust(width)}  {n}" for k, n in sorted(counts.items())]


def _result(ex: Exchange) -> Any:
    return ex.response.get("result") if ex.response else None


def _label(ex: Exchange) -> str:
    if ex.method == "tools/call" and isinstance(ex.params, dict):
        return f"tools/call {ex.params.get('name')}"
    return ex.method


def _errors(exchanges: list[Exchange], entries: list[Entry]) -> list[str]:
    errors = []
    for ex in exchanges:
        if ex.response is None:
            errors.append(f"{_label(ex)}: no response recorded (request #{ex.index})")
        elif isinstance(ex.response.get("error"), dict):
            err = ex.response["error"]
            errors.append(f"{_label(ex)}: JSON-RPC error {err.get('code')}: {err.get('message')}")
        elif isinstance(_result(ex), dict) and _result(ex).get("isError") is True:
            content = _result(ex).get("content") or [{}]
            text = content[0].get("text", "") if isinstance(content[0], dict) else ""
            errors.append(f"{_label(ex)}: tool error: {_first_line(text)}")
    for e in entries:
        if e.raw is not None:
            errors.append(f"non-JSON line ({e.dir}, t={e.t:.3f}s): {_first_line(e.raw)}")
    return errors


def summarize(name: str, header: Header, entries: list[Entry]) -> str:
    exchanges = build_exchanges(entries)
    directions = Counter(e.dir for e in entries)
    duration = entries[-1].t if entries else 0.0
    out = [
        f"Recording: {name}",
        f"  command:     {shlex.join(header.command)}",
        f"  recorded at: {header.recorded_at}",
        f"  duration:    {duration:.3f}s",
        f"  messages:    {len(entries)} ({directions['c2s']} client->server, "
        f"{directions['s2c']} server->client)",
        "",
        "Server",
    ]
    init = next((_result(ex) for ex in exchanges if ex.method == "initialize"), None)
    if isinstance(init, dict):
        info = init.get("serverInfo") or {}
        out.append(f"  name:         {info.get('name', '?')} {info.get('version', '')}".rstrip())
        out.append(f"  protocol:     {init.get('protocolVersion', '?')}")
        caps = sorted(init.get("capabilities") or {})
        out.append(f"  capabilities: {', '.join(caps) or '(none)'}")
    else:
        out.append("  (no initialize response recorded)")

    tools: dict[str, str] = {}
    for ex in exchanges:
        result = _result(ex)
        if ex.method == "tools/list" and isinstance(result, dict):
            for tool in result.get("tools") or []:
                if isinstance(tool, dict) and "name" in tool:
                    tools[str(tool["name"])] = _first_line(tool.get("description"))
    out += ["", f"Tools listed ({len(tools)})"]
    if tools:
        width = max(len(n) for n in tools)
        out += [f"  {n.ljust(width)}  {d}".rstrip() for n, d in tools.items()]
    else:
        out.append("  (none)")

    calls = Counter(str(ex.params.get("name")) for ex in exchanges
                    if ex.method == "tools/call" and isinstance(ex.params, dict))
    out += ["", "Requests by method", *_table(Counter(ex.method for ex in exchanges))]
    out += ["", "Calls per tool", *_table(calls)]
    errors = _errors(exchanges, entries)
    out += ["", f"Errors ({len(errors)})", *([f"  {e}" for e in errors] or ["  (none)"])]
    return printable("\n".join(out)) + "\n"
