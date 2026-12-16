"""`replay`: a mock stdio MCP server that answers from a recording."""

from __future__ import annotations

import copy
import json
import sys
from typing import IO, Any

from mcp_replay.matching import Matcher, build_exchanges, canonical
from mcp_replay.recording import Entry

NO_MATCH = -32000


def _error(msg_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": err}


def _short(text: str, limit: int = 200) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


class ReplayServer:
    def __init__(self, entries: list[Entry], log: IO[str] = sys.stderr) -> None:
        self.matcher = Matcher(build_exchanges(entries))
        self.log = log

    def handle(self, line: str) -> list[dict[str, Any]]:
        """Answer one incoming line. Returns the messages to write (possibly none)."""
        try:
            msg = json.loads(line)
        except ValueError:
            return [_error(None, -32700, "mcp-replay: parse error: request is not valid JSON")]
        if isinstance(msg, list):
            return [_error(None, -32600, "mcp-replay: JSON-RPC batches are not supported")]
        if not isinstance(msg, dict) or "method" not in msg or "id" not in msg:
            return []  # notifications and responses need no answer
        method, params, msg_id = msg["method"], msg.get("params"), msg["id"]
        ex = self.matcher.match(method, params)
        if ex is None:
            if method == "ping":
                return [{"jsonrpc": "2.0", "id": msg_id, "result": {}}]
            return [self._unmatched(msg_id, method, params)]
        if ex.response is None:
            self._report(f"recorded {method} request #{ex.index} never received a response")
            return [_error(msg_id, NO_MATCH,
                           f"mcp-replay: recorded {method} request never received a response")]
        response = copy.deepcopy(ex.response)
        response["id"] = msg_id
        return [response]

    def _unmatched(self, msg_id: Any, method: str, params: Any) -> dict[str, Any]:
        candidates = self.matcher.candidates(method, params)
        lines = [f"no match for {method} (request id {json.dumps(msg_id)})",
                 f"  received: {_short(canonical(params))}"]
        if candidates:
            lines.append("  closest recorded:")
            for n, (ex, score) in enumerate(candidates, 1):
                lines.append(f"    {n}. {ex.method} {_short(canonical(ex.params))}  (similarity {score})")
        else:
            lines.append("  the recording contains no requests")
        self._report("\n".join(lines))
        data = {
            "received": {"method": method, "params": params},
            "candidates": [{"method": ex.method, "params": ex.params, "similarity": score}
                           for ex, score in candidates],
        }
        return _error(msg_id, NO_MATCH, f"mcp-replay: no recorded response for {method}", data)

    def _report(self, text: str) -> None:
        print(f"mcp-replay: {text}", file=self.log, flush=True)

    def serve(self, stdin: IO[bytes], stdout: IO[bytes]) -> int:
        for raw in stdin:
            line = raw.decode("utf-8", errors="replace")
            if not line.strip():
                continue
            for out in self.handle(line):
                stdout.write((json.dumps(out, ensure_ascii=False) + "\n").encode("utf-8"))
                stdout.flush()
        return 0
