import json
import sys

from conftest import FAKE_SERVER, Client, fake_server_argv, run_cli

from mcp_replay.recording import read_recording

INIT = {"protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"}}


def recorder(path, *flags):
    argv = [sys.executable, "-m", "mcp_replay", "record", "-o", str(path), "--"]
    return Client(argv + fake_server_argv(*flags))


def call(name, **arguments):
    return {"name": name, "arguments": arguments}


def test_records_full_session(tmp_path):
    path = tmp_path / "s.jsonl"
    c = recorder(path)
    assert c.request("initialize", INIT)["result"]["serverInfo"]["name"] == "fake-server"
    c.notify("notifications/initialized")
    assert len(c.request("tools/list")["result"]["tools"]) == 5
    assert c.request("tools/call", call("echo", text="hi"))["result"]["content"][0]["text"] == "hi"
    assert c.request("tools/call", call("add", a=1, b=2))["result"]["content"][0]["text"] == "3"
    assert c.close() == 0

    header, entries = read_recording(path)
    assert header.command == [sys.executable, FAKE_SERVER]
    flow = [(e.dir, e.msg.get("method") or "response") for e in entries]
    assert flow == [
        ("c2s", "initialize"), ("s2c", "response"),
        ("c2s", "notifications/initialized"),
        ("c2s", "tools/list"), ("s2c", "response"),
        ("c2s", "tools/call"), ("s2c", "response"),
        ("c2s", "tools/call"), ("s2c", "notifications/message"), ("s2c", "response"),
    ]
    times = [e.t for e in entries]
    assert times == sorted(times) and times[0] >= 0


def test_forwards_bytes_unchanged(tmp_path):
    path = tmp_path / "s.jsonl"
    c = recorder(path)
    odd = b'{ "id" :1,"jsonrpc":"2.0",   "method":"ping"}\n'
    c.proc.stdin.write(odd)
    c.proc.stdin.flush()
    # the fake server answers with json.dumps output; the proxy must not reformat it
    assert c.proc.stdout.readline() == b'{"jsonrpc": "2.0", "id": 1, "result": {}}\n'
    c.close()
    _, entries = read_recording(path)
    assert entries[0].msg == {"id": 1, "jsonrpc": "2.0", "method": "ping"}
    assert list(entries[0].msg) == ["id", "jsonrpc", "method"]


def test_non_json_output_is_forwarded_and_recorded_raw(tmp_path):
    path = tmp_path / "s.jsonl"
    c = recorder(path, "--noise")
    assert c.proc.stdout.readline() == b"fake-server starting up (not JSON)\n"
    c.close()
    _, entries = read_recording(path)
    assert entries[0].dir == "s2c" and entries[0].raw == "fake-server starting up (not JSON)"


def test_large_messages_both_directions(tmp_path):
    path = tmp_path / "s.jsonl"
    c = recorder(path)
    size = 5 * 1024 * 1024
    r = c.request("tools/call", call("big", size=size))
    assert len(r["result"]["content"][0]["text"]) == size
    text = "y" * (2 * 1024 * 1024)
    assert c.request("tools/call", call("echo", text=text))["result"]["content"][0]["text"] == text
    assert c.close() == 0
    _, entries = read_recording(path)
    assert len(entries[1].msg["result"]["content"][0]["text"]) == size
    assert entries[2].msg["params"]["arguments"]["text"] == text


def test_server_crash(tmp_path):
    path = tmp_path / "s.jsonl"
    c = recorder(path)
    c.request("initialize", INIT)
    c.send({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": call("crash", code=7)})
    assert c.proc.stdout.readline() == b""  # proxy closes stdout when the server dies
    assert c.proc.wait(10) == 7
    assert b"server exited with code 7" in c.proc.stderr.read()
    c.close()
    _, entries = read_recording(path)  # still a valid recording
    assert entries[-1].dir == "c2s" and entries[-1].msg["id"] == 9


def test_server_command_not_found(tmp_path):
    path = tmp_path / "s.jsonl"
    result = run_cli("record", "-o", str(path), "--", "definitely-not-a-real-command-xyz")
    assert result.returncode == 127
    assert "cannot start server 'definitely-not-a-real-command-xyz'" in result.stderr
    assert not path.exists()


def test_missing_server_command(tmp_path):
    result = run_cli("record", "-o", str(tmp_path / "s.jsonl"))
    assert result.returncode == 2
    assert "needs a server command" in result.stderr


def test_unwritable_output(tmp_path):
    result = run_cli("record", "-o", str(tmp_path / "no" / "dir.jsonl"), "--", "true")
    assert result.returncode == 2
    assert "cannot write" in result.stderr


def test_recording_is_plain_jsonl(tmp_path):
    path = tmp_path / "s.jsonl"
    c = recorder(path)
    c.request("tools/list")
    c.close()
    for line in path.read_text(encoding="utf-8").splitlines():
        json.loads(line)


def test_sigterm_is_forwarded_to_server(tmp_path):
    import signal

    path = tmp_path / "s.jsonl"
    c = recorder(path)
    c.request("tools/list")  # server is up and serving
    c.proc.send_signal(signal.SIGTERM)
    assert c.proc.wait(10) == 128 + signal.SIGTERM
    c.close()
    assert len(read_recording(path)[1]) == 2


def test_every_response_is_recorded_after_its_request(tmp_path):
    path = tmp_path / "s.jsonl"
    c = recorder(path)
    for i in range(200):
        c.request("tools/call", call("echo", text=str(i)))
    c.close()
    _, entries = read_recording(path)
    seen = set()
    for e in entries:
        if e.dir == "c2s":
            seen.add(e.msg["id"])
        else:
            assert e.msg["id"] in seen, f"response {e.msg['id']} recorded before its request"
    assert len(seen) == 200


def test_bad_server_command_keeps_existing_recording(tmp_path):
    path = tmp_path / "old.jsonl"
    path.write_text("previous recording\n")
    result = run_cli("record", "-o", str(path), "--", "definitely-not-a-real-command-xyz")
    assert result.returncode == 127
    assert path.read_text() == "previous recording\n"


def test_new_recording_is_owner_only(tmp_path):
    import os
    import stat

    path = tmp_path / "s.jsonl"
    c = recorder(path)
    c.request("tools/list")
    c.close()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
