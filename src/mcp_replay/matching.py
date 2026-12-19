"""Pair recorded requests with their responses and match live requests against them."""

from __future__ import annotations

import difflib
import json
from dataclasses import dataclass, field
from typing import Any

from mcp_replay.recording import Entry

ANY_PARAMS_METHODS = {"initialize"}  # clientInfo/protocolVersion legitimately differ
REDACTED = "[REDACTED]"  # written by `redact`; matches any value at replay


def normalize(params: Any) -> Any:
    """Params as used for matching: missing/null equal {}, top-level `_meta` ignored."""
    if params is None:
        return {}
    if isinstance(params, dict) and "_meta" in params:
        return {k: v for k, v in params.items() if k != "_meta"}
    return params


def canonical(params: Any) -> str:
    return json.dumps(normalize(params), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@dataclass
class Exchange:
    """One recorded client request, its response (if any) and the notifications after it."""

    index: int
    method: str
    params: Any
    request_t: float
    response: dict[str, Any] | None = None
    response_t: float | None = None
    notifications: list[Entry] = field(default_factory=list)
    notifications_before_response: int = 0  # how many of them preceded the response

    @property
    def key(self) -> str:
        return request_key(self.method, self.params)


def _id_key(msg_id: Any) -> str:
    return json.dumps(msg_id)  # keeps 1 and "1" distinct


def build_exchanges(entries: list[Entry]) -> list[Exchange]:
    exchanges: list[Exchange] = []
    pending: dict[str, Exchange] = {}
    for e in entries:
        msg = e.msg
        if not isinstance(msg, dict):
            continue  # raw lines and batches take no part in replay
        if e.dir == "c2s" and "method" in msg and "id" in msg:
            ex = Exchange(len(exchanges), msg["method"], msg.get("params"), e.t)
            exchanges.append(ex)
            pending[_id_key(msg["id"])] = ex
        elif e.dir == "s2c" and "method" not in msg and "id" in msg:
            ex = pending.pop(_id_key(msg["id"]), None)
            if ex is not None:
                ex.response, ex.response_t = msg, e.t
                ex.notifications_before_response = len(ex.notifications)
        elif e.dir == "s2c" and "method" in msg and "id" not in msg and exchanges:
            exchanges[-1].notifications.append(e)
    return exchanges


def _wild_equal(recorded: Any, received: Any) -> bool:
    """Structural equality where a recorded REDACTED string matches anything."""
    if recorded == REDACTED:
        return True
    if isinstance(recorded, dict) and isinstance(received, dict):
        return recorded.keys() == received.keys() and all(
            _wild_equal(v, received[k]) for k, v in recorded.items())
    if isinstance(recorded, list) and isinstance(received, list):
        return len(recorded) == len(received) and all(map(_wild_equal, recorded, received))
    return recorded == received


def _has_redacted(value: Any) -> bool:
    return REDACTED in canonical(value)


def matches(ex: Exchange, method: str, params: Any) -> bool:
    if ex.key == request_key(method, params):
        return True
    return (ex.method == method and _has_redacted(ex.params)
            and _wild_equal(normalize(ex.params), normalize(params)))


def request_key(method: str, params: Any) -> str:
    return method if method in ANY_PARAMS_METHODS else f"{method} {canonical(params)}"


class Matcher:
    """Order-independent matching: first unused exchange, else reuse the last match."""

    expected: Exchange | None = None  # only sequential mode knows what should come next

    def __init__(self, exchanges: list[Exchange]) -> None:
        self.exchanges = exchanges
        self._by_key: dict[str, list[Exchange]] = {}
        for ex in exchanges:
            self._by_key.setdefault(ex.key, []).append(ex)
        self._used: set[int] = set()

    def match(self, method: str, params: Any) -> Exchange | None:
        found = self._by_key.get(request_key(method, params)) or [
            ex for ex in self.exchanges if matches(ex, method, params)]
        if not found:
            return None
        for ex in found:
            if ex.index not in self._used:
                self._used.add(ex.index)
                return ex
        return found[-1]

    def candidates(self, method: str, params: Any, limit: int = 3) -> list[tuple[Exchange, float]]:
        """Closest recorded requests: same method first, then by params similarity."""
        target = canonical(params)
        seen: dict[str, tuple[Exchange, float]] = {}
        for ex in self.exchanges:
            if ex.key not in seen:
                ratio = difflib.SequenceMatcher(None, target, canonical(ex.params)).ratio()
                seen[ex.key] = (ex, round(ratio, 2))
        ranked = sorted(seen.values(), key=lambda c: (c[0].method != method, -c[1]))
        return ranked[:limit]


class SequentialMatcher(Matcher):
    """Strict order: each request must equal the next recorded request."""

    def __init__(self, exchanges: list[Exchange]) -> None:
        super().__init__(exchanges)
        self._next = 0

    @property
    def expected(self) -> Exchange | None:  # type: ignore[override]
        return self.exchanges[self._next] if self._next < len(self.exchanges) else None

    def match(self, method: str, params: Any) -> Exchange | None:
        ex = self.expected
        if ex is None or not matches(ex, method, params):
            return None
        self._next += 1
        return ex

    def candidates(self, method: str, params: Any, limit: int = 3) -> list[tuple[Exchange, float]]:
        ex = self.expected
        if ex is None:
            return []
        return [(ex, round(difflib.SequenceMatcher(None, canonical(params),
                                                   canonical(ex.params)).ratio(), 2))]
