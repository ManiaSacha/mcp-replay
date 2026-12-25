import json
import sys

from conftest import Client, fake_server_argv, run_cli

from mcp_replay.recording import Entry, Header, write_recording

INIT = {"protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"}}


def call(name, **arguments):
    return {"name": name, "arguments": arguments}


def replayer(path):
    return Client([sys.executable, "-m", "mcp_replay", "replay", str(path)])


def record_session(path):
    argv = [sys.executable, "-m", "mcp_replay", "record", "-o", str(path), "--"]
    c = Client(argv + fake_server_argv())
    responses = {
        "init": c.request("initialize", INIT),
        "list": c.request("tools/list"),
        "echo": c.request("tools/call", call("echo", text="hello")),
        "add": c.request("tools/call", call("add", a=2, b=40)),
        "fail": c.request("tools/call", call("fail")),
    }
    assert c.close() == 0
    return responses


def strip_id(msg):
    return {k: v for k, v in msg.items() if k != "id"}


def test_record_then_replay_round_trip(tmp_path):
    path = tmp_path / "s.jsonl"
    live = record_session(path)
    c = replayer(path)
    # different client info, string ids, different order
    other_init = {**INIT, "clientInfo": {"name": "another-client", "version": "9"}}
    init = c.request("initialize", other_init, msg_id="init-1")
    assert init["id"] == "init-1" and strip_id(init) == strip_id(live["init"])
    c.notify("notifications/initialized")
    replayed = {
        "fail": c.request("tools/call", call("fail"), msg_id=100),
        "add": c.request("tools/call", {"arguments": {"b": 40, "a": 2}, "name": "add"}, msg_id=101),
        "echo": c.request("tools/call", call("echo", text="hello"), msg_id="x"),
        "list": c.request("tools/list", msg_id=102),
    }
    for name, msg in replayed.items():
        assert strip_id(msg) == strip_id(live[name]), name
    assert replayed["echo"]["id"] == "x" and replayed["list"]["id"] == 102
    # repeated calls keep answering with the last match
    assert strip_id(c.request("tools/list")) == strip_id(live["list"])
    assert c.close() == 0


def test_meta_is_ignored_for_matching(tmp_path):
    path = tmp_path / "s.jsonl"
    live = record_session(path)
    c = replayer(path)
    got = c.request("tools/call", {**call("echo", text="hello"), "_meta": {"progressToken": 77}})
    assert strip_id(got) == strip_id(live["echo"])
    c.close()


def test_unmatched_request_gives_clear_error(tmp_path):
    path = tmp_path / "s.jsonl"
    record_session(path)
    c = replayer(path)
    got = c.request("tools/call", call("echo", text="hellp"), msg_id=7)
    assert got["id"] == 7
    err = got["error"]
    assert err["code"] == -32000
    assert err["message"] == "mcp-replay: no recorded response for tools/call"
    assert err["data"]["received"] == {"method": "tools/call", "params": call("echo", text="hellp")}
    assert err["data"]["candidates"][0]["params"] == call("echo", text="hello")
    assert len(err["data"]["candidates"]) == 3
    c.close()


def test_unmatched_report_on_stderr(tmp_path):
    path = tmp_path / "s.jsonl"
    record_session(path)
    line = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                       "params": call("echo", text="hellp")})
    result = run_cli("replay", str(path), input=line + "\n")
    assert result.returncode == 0
    assert "no match for tools/call (request id 7)" in result.stderr
    assert 'received: {"arguments":{"text":"hellp"},"name":"echo"}' in result.stderr
    assert '1. tools/call {"arguments":{"text":"hello"},"name":"echo"}' in result.stderr


def test_ping_and_notifications_and_bad_input(tmp_path):
    path = tmp_path / "s.jsonl"
    write_recording(path, Header(["srv"]), [])
    lines = [
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        "not json",
        json.dumps([{"jsonrpc": "2.0", "id": 1, "method": "ping"}]),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
    ]
    result = run_cli("replay", str(path), input="\n".join(lines) + "\n")
    out = [json.loads(x) for x in result.stdout.splitlines()]
    assert out[0]["error"]["code"] == -32700 and out[0]["id"] is None
    assert out[1]["error"]["message"] == "mcp-replay: JSON-RPC batches are not supported"
    assert out[2] == {"jsonrpc": "2.0", "id": 2, "result": {}}
    assert out[3]["error"]["code"] == -32000 and out[3]["error"]["data"]["candidates"] == []
    assert len(out) == 4
    assert "the recording contains no requests" in result.stderr


def test_request_without_recorded_response(tmp_path):
    path = tmp_path / "s.jsonl"
    write_recording(path, Header(["srv"]), [
        Entry(0, "c2s", msg={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": call("crash")})])
    line = json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": call("crash")})
    result = run_cli("replay", str(path), input=line + "\n")
    err = json.loads(result.stdout)["error"]
    assert "never received a response" in err["message"]


def test_bad_recording_file(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text("not a recording\n")
    result = run_cli("replay", str(path))
    assert result.returncode == 2
    assert "bad.jsonl:1: invalid JSON" in result.stderr


def test_unmatched_report_neutralizes_terminal_escapes(tmp_path):
    path = tmp_path / "s.jsonl"
    write_recording(path, Header(["srv"]), [])
    line = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "x\x9b2J", "params": {}},
                      ensure_ascii=False)
    result = run_cli("replay", str(path), input=line + "\n")
    assert "\x9b" not in result.stderr and "x\\x9b2J" in result.stderr
