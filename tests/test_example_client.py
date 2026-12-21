"""Example: testing an MCP client against a recording instead of a real server.

`WeatherBot` stands in for the code you want to test. In production it is pointed
at the real server command; in tests it is pointed at `mcp-replay replay`, which
answers from `fixtures/fake_server.jsonl` with no network, API keys or real server.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import cli_env

RECORDING = Path(__file__).parent / "fixtures" / "fake_server.jsonl"


class WeatherBot:
    """A tiny MCP client: the code under test."""

    def __init__(self, server_command: list[str], env: dict[str, str] | None = None) -> None:
        self.proc = subprocess.Popen(server_command, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, env=env)
        self.next_id = 0
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "weather-bot", "version": "0.1"}})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _send(self, msg: dict) -> None:
        self.proc.stdin.write((json.dumps(msg) + "\n").encode())
        self.proc.stdin.flush()

    def rpc(self, method: str, params: dict | None = None) -> dict:
        self.next_id += 1
        self._send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}})
        while True:
            msg = json.loads(self.proc.stdout.readline())
            if msg.get("id") == self.next_id:
                if "error" in msg:
                    raise RuntimeError(msg["error"]["message"])
                return msg["result"]

    def tool_names(self) -> list[str]:
        return [t["name"] for t in self.rpc("tools/list")["tools"]]

    def add(self, a: int, b: int) -> int:
        result = self.rpc("tools/call", {"name": "add", "arguments": {"a": a, "b": b}})
        return int(result["content"][0]["text"])

    def close(self) -> int:
        self.proc.stdin.close()
        return self.proc.wait(10)


@pytest.fixture
def bot():
    # With mcp-replay installed this is simply ["mcp-replay", "replay", ..., "--strict"].
    command = [sys.executable, "-m", "mcp_replay", "replay", str(RECORDING), "--strict"]
    bot = WeatherBot(command, env=cli_env())
    yield bot
    assert bot.close() == 0, "the client sent a request the recording cannot answer"


def test_lists_tools(bot):
    assert "add" in bot.tool_names()


def test_adds_numbers(bot):
    assert bot.add(2, 40) == 42


def test_unrecorded_call_fails_clearly():
    command = [sys.executable, "-m", "mcp_replay", "replay", str(RECORDING)]
    bot = WeatherBot(command, env=cli_env())
    with pytest.raises(RuntimeError, match="no recorded response for tools/call"):
        bot.add(1, 1)
    bot.close()
