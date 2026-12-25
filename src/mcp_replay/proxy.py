"""`record`: a transparent stdio proxy between an MCP client and a real server.

Bytes are forwarded unchanged, one line at a time. A parsed copy of each line is
logged; parsing never affects what is forwarded. Threads with readline() are used
instead of asyncio because they impose no line-length limit.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from typing import BinaryIO

from mcp_replay.recording import Header, RecordingWriter, entry_from_wire

SHUTDOWN_GRACE = 5.0  # seconds the server gets to exit after the client closes stdin


class _Log:
    def __init__(self, writer: RecordingWriter) -> None:
        self._writer = writer
        self._lock = threading.Lock()
        self._start = time.monotonic()
        self.count = 0

    def now(self) -> float:
        return time.monotonic() - self._start

    def write(self, t: float, direction: str, line: bytes) -> None:
        with self._lock:
            self._writer.write(entry_from_wire(t, direction, line))
            self.count += 1


def _pump(src: BinaryIO, dst: BinaryIO, log: _Log, direction: str) -> None:
    """Log each line from src, then copy it to dst, until EOF or until dst is gone."""
    while True:
        line = src.readline()
        if not line:
            return
        # Log before forwarding: the peer cannot answer a line it has not seen yet,
        # so a request is always recorded before its response.
        log.write(log.now(), direction, line)
        try:
            dst.write(line)
            dst.flush()
        except (BrokenPipeError, OSError, ValueError):
            return  # the other side is gone


def _client_to_server(proc: subprocess.Popen[bytes], log: _Log) -> None:
    assert proc.stdin is not None
    _pump(sys.stdin.buffer, proc.stdin, log, "c2s")
    try:
        proc.stdin.close()
    except OSError:
        pass
    try:  # client is done: give the server a moment to exit on its own
        proc.wait(SHUTDOWN_GRACE)
    except subprocess.TimeoutExpired:
        proc.terminate()


def record(output: str, command: list[str]) -> int:
    if not command:
        print("mcp-replay: record needs a server command after --", file=sys.stderr)
        return 2
    try:  # start the server first, so a typo in its command never truncates OUTPUT
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    except OSError as e:
        print(f"mcp-replay: cannot start server {command[0]!r}: {e.strerror}", file=sys.stderr)
        return 127
    try:  # recordings may hold credentials: new files are readable by the owner only
        fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        out = open(fd, "w", encoding="utf-8", newline="\n")
    except OSError as e:
        proc.kill()
        proc.wait()
        print(f"mcp-replay: cannot write {output}: {e.strerror}", file=sys.stderr)
        return 2
    with out:
        log = _Log(RecordingWriter(out, Header(command=command)))
        forward = lambda signum, _frame: proc.send_signal(signum)  # noqa: E731
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, forward)
        # Daemon: if the server dies first, this thread may stay blocked on our stdin.
        threading.Thread(target=_client_to_server, args=(proc, log), daemon=True).start()
        assert proc.stdout is not None
        _pump(proc.stdout, sys.stdout.buffer, log, "s2c")
        try:
            code = proc.wait(SHUTDOWN_GRACE)
        except subprocess.TimeoutExpired:  # server closed stdout but kept running
            proc.terminate()
            code = proc.wait()
    if code < 0:  # killed by a signal
        code = 128 - code
    status = "" if code == 0 else f"; server exited with code {code}"
    print(f"mcp-replay: recorded {log.count} messages to {output}{status}", file=sys.stderr)
    return code
