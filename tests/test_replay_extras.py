import io
import json
import time

from conftest import run_cli

from mcp_replay.recording import Entry, Header, write_recording
from mcp_replay.replay import ReplayServer


def req(t, i, method, params=None):
    msg = {"jsonrpc": "2.0", "id": i, "method": method}
    if params is not None:
        msg["params"] = params
    return Entry(t, "c2s", msg=msg)


def res(t, i, result):
    return Entry(t, "s2c", msg={"jsonrpc": "2.0", "id": i, "result": result})


def note(t, data):
    return Entry(t, "s2c", msg={"jsonrpc": "2.0", "method": "notifications/message",
                                "params": {"data": data}})


def lines(*msgs):
    return "".join(json.dumps(m) + "\n" for m in msgs)


def rq(i, method, params=None):
    m = {"jsonrpc": "2.0", "id": i, "method": method}
    if params is not None:
        m["params"] = params
    return m


def replay(path, stdin, *flags):
    result = run_cli("replay", str(path), *flags, input=stdin)
    return result, [json.loads(x) for x in result.stdout.splitlines()]


def recording(tmp_path, entries):
    path = tmp_path / "s.jsonl"
    write_recording(path, Header(["srv"]), entries)
    return path


ABC = [req(0, 1, "a"), res(0.1, 1, "A"), req(1, 2, "b"), res(1.1, 2, "B"),
       req(2, 3, "c"), res(2.1, 3, "C")]


def test_sequential_in_order(tmp_path):
    path = recording(tmp_path, ABC)
    result, out = replay(path, lines(rq(10, "a"), rq(11, "b"), rq(12, "c")), "--mode", "sequential")
    assert [m["result"] for m in out] == ["A", "B", "C"] and result.returncode == 0


def test_sequential_out_of_order_names_expected(tmp_path):
    path = recording(tmp_path, ABC)
    result, out = replay(path, lines(rq(1, "a"), rq(2, "c"), rq(3, "b")), "--mode", "sequential")
    assert out[0]["result"] == "A"
    assert out[1]["error"]["data"]["candidates"][0]["method"] == "b"
    assert "expected next:\n    1. b {}" in result.stderr
    assert out[2]["result"] == "B"  # a mismatch does not advance the position


def test_sequential_exhausted(tmp_path):
    path = recording(tmp_path, ABC[:2])
    result, out = replay(path, lines(rq(1, "a"), rq(2, "a")), "--mode", "sequential")
    assert out[1]["error"]["code"] == -32000
    assert "recording exhausted" in result.stderr


def test_match_mode_ignores_order(tmp_path):
    path = recording(tmp_path, ABC)
    _, out = replay(path, lines(rq(1, "c"), rq(2, "a")))
    assert [m["result"] for m in out] == ["C", "A"]


def test_strict_exits_after_first_unmatched(tmp_path):
    path = recording(tmp_path, ABC)
    result, out = replay(path, lines(rq(1, "a"), rq(2, "zzz"), rq(3, "b")), "--strict")
    assert result.returncode == 1
    assert len(out) == 2 and out[1]["error"]["code"] == -32000  # error is still sent
    assert "--strict: stopping" in result.stderr


def test_non_strict_keeps_serving(tmp_path):
    path = recording(tmp_path, ABC)
    result, out = replay(path, lines(rq(1, "zzz"), rq(2, "b")))
    assert result.returncode == 0 and out[1]["result"] == "B"


NOTES = [req(0, 1, "go"), note(0.1, "before"), res(0.2, 1, "done"), note(0.3, "after"),
         req(1, 2, "next"), res(1.1, 2, "ok")]


def test_notifications_replayed_in_recorded_order(tmp_path):
    path = recording(tmp_path, NOTES)
    _, out = replay(path, lines(rq(9, "go")))
    assert [m.get("params", {}).get("data") or m["result"] for m in out] == [
        "before", "done", "after"]
    assert out[1]["id"] == 9 and "id" not in out[0]


def test_notifications_skip(tmp_path):
    path = recording(tmp_path, NOTES)
    _, out = replay(path, lines(rq(9, "go")), "--notifications", "skip")
    assert out == [{"jsonrpc": "2.0", "id": 9, "result": "done"}]


def test_latency_delays():
    entries = [req(1.0, 1, "go"), note(1.2, "n"), res(1.5, 1, "done")]
    timed = ReplayServer(entries, latency=True, log=io.StringIO())
    instant = ReplayServer(entries, log=io.StringIO())
    line = json.dumps(rq(1, "go"))
    assert [round(d, 6) for d, _ in timed.handle(line)] == [0.2, 0.3]
    assert [d for d, _ in instant.handle(line)] == [0.0, 0.0]


def test_latency_end_to_end(tmp_path):
    path = recording(tmp_path, [req(0, 1, "slow"), res(0.5, 1, "S")])
    start = time.monotonic()
    _, out = replay(path, lines(rq(1, "slow")), "--latency")
    assert time.monotonic() - start >= 0.5 and out[0]["result"] == "S"
