"""`replay`: a mock stdio MCP server that answers from a recording."""

from __future__ import annotations

import copy
import json
import sys
import time
from typing import IO, Any

from mcp_replay.inspect import printable
from mcp_replay.matching import Exchange, Matcher, SequentialMatcher, build_exchanges, canonical
from mcp_replay.recording import Entry

NO_MATCH = -32000

Message = dict[str, Any]
Output = list[tuple[float, Message]]  # (seconds to wait before sending, message)


def _error(msg_id: Any, code: int, message: str, data: Any = None) -> Message:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": err}


def _short(text: str, limit: int = 200) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


class ReplayServer:
    def __init__(
        self,
        entries: list[Entry],
        *,
        mode: str = "match",
        strict: bool = False,
        notifications: bool = True,
        latency: bool = False,
        log: IO[str] = sys.stderr,
    ) -> None:
        matcher_cls = SequentialMatcher if mode == "sequential" else Matcher
        self.matcher = matcher_cls(build_exchanges(entries))
        self.strict, self.notifications, self.latency = strict, notifications, latency
        self.failed = False  # set on any request the recording cannot answer
        self.log = log

    def handle(self, line: str) -> Output:
        """Answer one incoming line: the messages to write, each after a delay."""
        try:
            msg = json.loads(line)
        except ValueError:
            return [(0.0, _error(None, -32700, "mcp-replay: parse error: invalid JSON"))]
        if isinstance(msg, list):
            return [(0.0, _error(None, -32600, "mcp-replay: JSON-RPC batches are not supported"))]
        if not isinstance(msg, dict) or "method" not in msg or "id" not in msg:
            return []  # notifications and responses need no answer
        method, params, msg_id = msg["method"], msg.get("params"), msg["id"]
        ex = self.matcher.match(method, params)
        if ex is None and method == "ping":
            return [(0.0, {"jsonrpc": "2.0", "id": msg_id, "result": {}})]
        if ex is None:
            self.failed = True
            return [(0.0, self._unmatched(msg_id, method, params))]
        if ex.response is None:
            self.failed = True
            self._report(f"recorded {method} request #{ex.index} never received a response")
            text = f"mcp-replay: recorded {method} request never received a response"
            return [(0.0, _error(msg_id, NO_MATCH, text))]
        response = copy.deepcopy(ex.response)
        response["id"] = msg_id
        return self._timeline(ex, response)

    def _timeline(self, ex: Exchange, response: Message) -> Output:
        """The response plus recorded server notifications, in recorded order and timing."""
        assert ex.response_t is not None
        events = [(n.t, n.msg) for n in ex.notifications] if self.notifications else []
        pos = ex.notifications_before_response if self.notifications else 0
        events.insert(pos, (ex.response_t, response))
        out: Output = []
        last = ex.request_t
        for t, msg in events:
            out.append((max(0.0, t - last) if self.latency else 0.0, msg))
            last = max(last, t)
        return out

    def _unmatched(self, msg_id: Any, method: str, params: Any) -> Message:
        candidates = self.matcher.candidates(method, params)
        lines = [f"no match for {method} (request id {json.dumps(msg_id)})",
                 f"  received: {_short(canonical(params))}"]
        if isinstance(self.matcher, SequentialMatcher):
            label = "  expected next:" if candidates else "  recording exhausted: no requests left"
        else:
            label = "  closest recorded:" if candidates else "  the recording contains no requests"
        lines.append(label)
        for n, (ex, score) in enumerate(candidates, 1):
            lines.append(f"    {n}. {ex.method} {_short(canonical(ex.params))}  (similarity {score})")
        self._report("\n".join(lines))
        data = {
            "received": {"method": method, "params": params},
            "candidates": [{"method": ex.method, "params": ex.params, "similarity": score}
                           for ex, score in candidates],
        }
        return _error(msg_id, NO_MATCH, f"mcp-replay: no recorded response for {method}", data)

    def _report(self, text: str) -> None:
        print(f"mcp-replay: {printable(text)}", file=self.log, flush=True)

    def serve(self, stdin: IO[bytes], stdout: IO[bytes]) -> int:
        for raw in stdin:
            line = raw.decode("utf-8", errors="replace")
            if not line.strip():
                continue
            for delay, out in self.handle(line):
                if delay:
                    time.sleep(delay)
                stdout.write((json.dumps(out, ensure_ascii=False) + "\n").encode("utf-8"))
                stdout.flush()
            if self.strict and self.failed:
                self._report("--strict: stopping after unmatched request")
                return 1
        return 0
