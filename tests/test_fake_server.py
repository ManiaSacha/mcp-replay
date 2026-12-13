from conftest import Client, fake_server_argv

INIT = {"protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"}}


def test_session():
    c = Client(fake_server_argv())
    init = c.request("initialize", INIT)
    assert init["result"]["serverInfo"]["name"] == "fake-server"
    c.notify("notifications/initialized")
    tools = c.request("tools/list")["result"]["tools"]
    assert [t["name"] for t in tools] == ["echo", "add", "big", "fail", "crash"]
    echo = c.request("tools/call", {"name": "echo", "arguments": {"text": "hi"}}, msg_id="s1")
    assert echo == {"jsonrpc": "2.0", "id": "s1",
                    "result": {"content": [{"type": "text", "text": "hi"}]}}
    assert c.request("tools/call", {"name": "fail", "arguments": {}})["result"]["isError"] is True
    assert c.request("nope")["error"]["code"] == -32601
    assert c.close() == 0


def test_add_sends_notification_before_response():
    c = Client(fake_server_argv())
    c.send({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "add", "arguments": {"a": 2, "b": 3}}})
    assert c.recv()["method"] == "notifications/message"
    assert c.recv()["result"]["content"][0]["text"] == "5"
    c.close()


def test_big_payload():
    c = Client(fake_server_argv())
    r = c.request("tools/call", {"name": "big", "arguments": {"size": 1_000_000}})
    assert len(r["result"]["content"][0]["text"]) == 1_000_000
    c.close()


def test_crash_exits_without_answer():
    c = Client(fake_server_argv())
    c.send({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "crash", "arguments": {"code": 7}}})
    assert c.proc.stdout.readline() == b""
    assert c.close() == 7


def test_noise_flag_prints_non_json_line():
    c = Client(fake_server_argv("--noise"))
    assert b"not JSON" in c.proc.stdout.readline()
    c.close()
