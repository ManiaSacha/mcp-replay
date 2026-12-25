import sys

from conftest import Client, fake_server_argv, run_cli

from mcp_replay.recording import Header, write_recording

INIT = {"protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"}}


def call(name, **arguments):
    return {"name": name, "arguments": arguments}


def test_inspect_recorded_session(tmp_path):
    path = tmp_path / "s.jsonl"
    argv = [sys.executable, "-m", "mcp_replay", "record", "-o", str(path), "--"]
    c = Client(argv + fake_server_argv("--noise"))
    c.proc.stdout.readline()  # noise line
    c.request("initialize", INIT)
    c.notify("notifications/initialized")
    c.request("tools/list")
    c.request("tools/call", call("echo", text="a"))
    c.request("tools/call", call("echo", text="b"))
    c.request("tools/call", call("add", a=1, b=2))
    c.request("tools/call", call("fail"))
    c.request("tools/call", call("nope"))
    c.send({"jsonrpc": "2.0", "id": 99, "method": "tools/call", "params": call("crash")})
    c.proc.wait(10)
    c.close()

    result = run_cli("inspect", str(path))
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert f"Recording: {path}" in out
    assert "fake_server.py --noise" in out
    assert "messages:    18 (9 client->server, 9 server->client)" in out
    assert "name:         fake-server 1.0.0" in out
    assert "protocol:     2025-06-18" in out
    assert "capabilities: logging, tools" in out
    assert "Tools listed (5)" in out and "  echo   Echo the given text." in out
    assert "  tools/call  6\n" in out and "  initialize  1\n" in out
    assert "Calls per tool\n  add    1\n  crash  1\n  echo   2\n  fail   1\n  nope   1\n" in out
    assert "Errors (4)" in out
    assert "tools/call fail: tool error: something went wrong" in out
    assert "tools/call nope: JSON-RPC error -32602: Unknown tool: nope" in out
    assert "tools/call crash: no response recorded" in out
    assert "non-JSON line (s2c, t=" in out and "fake-server starting up" in out


def test_inspect_empty_recording(tmp_path):
    path = tmp_path / "e.jsonl"
    write_recording(path, Header(["srv", "--opt", "a b"]), [])
    out = run_cli("inspect", str(path)).stdout
    assert "command:     srv --opt 'a b'" in out
    assert "(no initialize response recorded)" in out
    assert "Tools listed (0)" in out and "Errors (0)" in out


def test_inspect_bad_file(tmp_path):
    result = run_cli("inspect", str(tmp_path / "missing.jsonl"))
    assert result.returncode == 2 and "cannot open recording" in result.stderr


def test_inspect_neutralizes_terminal_escapes(tmp_path):
    from mcp_replay.recording import Entry

    path = tmp_path / "esc.jsonl"
    evil = "\x1b]0;pwned\x07\x1b[2Jhidden\x9b31m"
    write_recording(path, Header(["srv\x1b[31m"]), [
        Entry(0, "c2s", msg={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}),
        Entry(0, "s2c", msg={"jsonrpc": "2.0", "id": 1,
                             "result": {"tools": [{"name": "x", "description": evil}]}}),
        Entry(0, "s2c", raw="log \x1b[2J line"),
    ])
    out = run_cli("inspect", str(path)).stdout
    assert "\x1b" not in out and "\x07" not in out and "\x9b" not in out
    assert "\\x1b]0;pwned\\x07\\x1b[2Jhidden\\x9b31m" in out
    assert "srv\\x1b[31m" in out
