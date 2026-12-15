"""Command-line entry point for mcp-replay."""

from __future__ import annotations

import argparse
import os
import sys

from mcp_replay import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcp-replay",
        description="Record and replay MCP stdio sessions as deterministic mock servers.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    rec = sub.add_parser(
        "record",
        help="record a session by proxying a real stdio server",
        description="Spawn SERVER_CMD, forward stdio both ways unchanged, and log every message.",
        usage="%(prog)s -o FILE -- SERVER_CMD [ARGS...]",
    )
    rec.add_argument("-o", "--output", required=True, metavar="FILE", help="recording to write")
    rec.add_argument("server", nargs=argparse.REMAINDER, help="server command, after --")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "record":
        from mcp_replay.proxy import record

        server = args.server[1:] if args.server[:1] == ["--"] else args.server
        code = record(args.output, server)
        # The client->server thread may still be blocked reading our stdin, and normal
        # interpreter shutdown aborts on a daemon thread holding sys.stdin's lock.
        # The recording is closed by now, so exit directly.
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)
    return 0
