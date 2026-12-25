import json
import os

import pytest
from conftest import run_cli

from mcp_replay.recording import Entry, Header, read_recording, write_recording
from mcp_replay.redact import redact_file

SECRET_ENTRIES = [
    Entry(0.0, "c2s", msg={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "fetch", "arguments": {"url": "https://x.test", "API_KEY": "sk-live123",
                                       "nested": [{"token": {"deep": "t0k"}}]}}}),
    Entry(0.1, "s2c", msg={"jsonrpc": "2.0", "id": 1, "result": {"content": [
        {"type": "text", "text": "used key sk-live123 and sk-other9"}]}}),
    Entry(0.2, "s2c", raw="debug: auth sk-live123"),
]


@pytest.fixture
def secret(tmp_path):
    path = tmp_path / "in.jsonl"
    write_recording(path, Header(["srv", "--api-key", "sk-cli", "--token=abc", "pos"]),
                    SECRET_ENTRIES)
    return path


def test_redact_by_key_and_pattern(secret, tmp_path):
    out = tmp_path / "out.jsonl"
    counts = redact_file(str(secret), str(out), ["api_key", "token"], [r"sk-[a-z0-9]+"])
    header, entries = read_recording(out)
    args = entries[0].msg["params"]["arguments"]
    assert args["API_KEY"] == "[REDACTED]"  # case-insensitive
    assert args["nested"][0]["token"] == "[REDACTED]"  # any depth, whole value
    assert args["url"] == "https://x.test"
    assert entries[1].msg["result"]["content"][0]["text"] == "used key [REDACTED] and [REDACTED]"
    assert entries[2].raw == "debug: auth [REDACTED]"
    assert header.command == ["srv", "--api-key", "[REDACTED]", "--token=[REDACTED]", "pos"]
    assert counts["api_key"] == 2 and counts["token"] == 2 and counts["pattern#1"] == 3
    assert "sk-" not in out.read_text()


def test_original_is_never_modified(secret, tmp_path):
    before = secret.read_bytes()
    mtime = os.stat(secret).st_mtime_ns
    redact_file(str(secret), str(tmp_path / "out.jsonl"), ["token"], [])
    assert secret.read_bytes() == before and os.stat(secret).st_mtime_ns == mtime


def test_refuses_same_path(secret, tmp_path, monkeypatch):
    before = secret.read_bytes()
    with pytest.raises(ValueError, match="must differ from the input"):
        redact_file(str(secret), str(secret), ["token"], [])
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="must differ"):
        redact_file("in.jsonl", "./sub/../in.jsonl", ["token"], [])
    link = tmp_path / "link.jsonl"
    link.symlink_to(secret)
    with pytest.raises(ValueError, match="must differ"):
        redact_file(str(secret), str(link), ["token"], [])
    assert secret.read_bytes() == before


def test_overwrites_existing_output_atomically(secret, tmp_path):
    out = tmp_path / "out.jsonl"
    out.write_text("old")
    redact_file(str(secret), str(out), ["token"], [])
    read_recording(out)
    assert not [p for p in os.listdir(tmp_path) if p.endswith(".tmp")]


def test_cli_summary_and_errors(secret, tmp_path):
    out = tmp_path / "out.jsonl"
    r = run_cli("redact", str(secret), "-o", str(out), "--key", "api_key", "--pattern", "sk-other9")
    assert r.returncode == 0
    assert "redacted 3 values (api_key: 2, pattern#1: 1)" in r.stderr
    r = run_cli("redact", str(secret), "-o", str(out))
    assert r.returncode == 2 and "nothing to redact" in r.stderr
    r = run_cli("redact", str(secret), "-o", str(out), "--pattern", "(")
    assert r.returncode == 2 and "invalid --pattern" in r.stderr
    r = run_cli("redact", str(secret), "-o", str(secret), "--key", "x")
    assert r.returncode == 2 and "must differ" in r.stderr
    r = run_cli("redact", str(tmp_path / "nope.jsonl"), "-o", str(out), "--key", "x")
    assert r.returncode == 2 and "cannot open recording" in r.stderr


def test_redacted_recording_still_replays(tmp_path):
    src, clean = tmp_path / "in.jsonl", tmp_path / "clean.jsonl"
    call = {"name": "fetch", "arguments": {"url": "https://x.test", "api_key": "sk-real"}}
    write_recording(src, Header(["srv"]), [
        Entry(0, "c2s", msg={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call}),
        Entry(0, "s2c", msg={"jsonrpc": "2.0", "id": 1, "result": {"ok": True}}),
    ])
    redact_file(str(src), str(clean), ["api_key"], [])

    def ask(arguments):
        line = json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                           "params": {"name": "fetch", "arguments": arguments}})
        return json.loads(run_cli("replay", str(clean), input=line + "\n").stdout)

    # a live client sends whatever real key it has: the redacted field matches anything
    assert ask({"url": "https://x.test", "api_key": "sk-different"})["result"] == {"ok": True}
    # other fields must still match exactly
    assert "error" in ask({"url": "https://y.test", "api_key": "sk-different"})
    assert "error" in ask({"url": "https://x.test"})


def test_key_inside_json_text(tmp_path):
    """MCP tool results usually carry JSON as text: --key must reach inside it."""
    src, out = tmp_path / "in.jsonl", tmp_path / "out.jsonl"
    inner = json.dumps({"token": "s3cr3t", "user": "bob", "nested": {"api_key": "k3y"}})
    untouched = '{"user":   "bob"}'
    write_recording(src, Header(["srv"]), [Entry(0, "s2c", msg={
        "jsonrpc": "2.0", "id": 1,
        "result": {"content": [{"type": "text", "text": inner},
                               {"type": "text", "text": untouched},
                               {"type": "text", "text": "{not json"}]}})])
    counts = redact_file(str(src), str(out), ["token", "api_key"], [])
    content = read_recording(out)[1][0].msg["result"]["content"]
    assert json.loads(content[0]["text"]) == {
        "token": "[REDACTED]", "user": "bob", "nested": {"api_key": "[REDACTED]"}}
    assert content[1]["text"] == untouched  # no match: original formatting kept
    assert content[2]["text"] == "{not json"
    assert counts["token"] == 1 and counts["api_key"] == 1
    assert "s3cr3t" not in out.read_text() and "k3y" not in out.read_text()
