import json
import os
import subprocess
import sys
from pathlib import Path

SRC = str(Path(__file__).resolve().parent.parent / "src")


def cli_env() -> dict[str, str]:
    """Environment that lets `python -m mcp_replay` run from a source checkout."""
    env = dict(os.environ)
    env["PYTHONPATH"] = SRC + os.pathsep + env.get("PYTHONPATH", "")
    return env


def run_cli(*args: str, **kwargs) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "mcp_replay", *args],
        capture_output=True,
        text=True,
        timeout=30,
        env=cli_env(),
        **kwargs,
    )


FAKE_SERVER = str(Path(__file__).resolve().parent / "fake_server.py")


class Client:
    """Minimal line-oriented JSON-RPC client driving a subprocess over stdio."""

    def __init__(self, argv: list[str]) -> None:
        self.proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=cli_env(),
        )
        self._next_id = 0

    def send(self, msg: dict) -> None:
        self.proc.stdin.write((json.dumps(msg) + "\n").encode())
        self.proc.stdin.flush()

    def recv(self) -> dict:
        line = self.proc.stdout.readline()
        assert line, "server closed stdout"
        return json.loads(line)

    def request(self, method: str, params: dict | None = None, msg_id=None) -> dict:
        """Send a request and return its response, skipping notifications."""
        if msg_id is None:
            msg_id = self._next_id
            self._next_id += 1
        msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        while True:
            reply = self.recv()
            if "id" in reply:
                return reply

    def notify(self, method: str, params: dict | None = None) -> None:
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)

    def close(self, timeout: float = 10) -> int:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            return self.proc.wait(timeout)
        finally:
            self.proc.stdout.close()
            self.proc.stderr.close()


def fake_server_argv(*flags: str) -> list[str]:
    return [sys.executable, FAKE_SERVER, *flags]
