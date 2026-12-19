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

    rep = sub.add_parser(
        "replay",
        help="serve a recording as a mock stdio MCP server",
        description="Answer MCP requests on stdin from a recording, on stdout.",
    )
    rep.add_argument("recording", help="recording file to serve")
    rep.add_argument("--mode", choices=["match", "sequential"], default="match",
                     help="match: order-independent (default); sequential: strict recorded order")
    rep.add_argument("--strict", action="store_true",
                     help="exit with code 1 after the first request the recording cannot answer")
    rep.add_argument("--notifications", choices=["replay", "skip"], default="replay",
                     help="replay recorded server notifications (default) or skip them")
    rep.add_argument("--latency", action="store_true",
                     help="reproduce recorded response timing (default: answer instantly)")

    ins = sub.add_parser("inspect", help="summarize a recording",
                         description="Print server info, tools, calls per tool and errors.")
    ins.add_argument("recording", help="recording file to summarize")

    red = sub.add_parser(
        "redact", help="write a copy of a recording with sensitive values scrubbed",
        description="Replace values of the given keys, and text matching the given regexes, "
                    'with "[REDACTED]". The input file is never modified.')
    red.add_argument("recording", help="recording to read")
    red.add_argument("-o", "--output", required=True, metavar="FILE", help="redacted copy to write")
    red.add_argument("--key", action="append", default=[], metavar="NAME",
                     help="redact values of this key at any depth (repeatable; case-insensitive)")
    red.add_argument("--pattern", action="append", default=[], metavar="REGEX",
                     help="redact text matching this regex in any string (repeatable)")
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
    if args.command == "replay":
        from mcp_replay.recording import RecordingError, read_recording
        from mcp_replay.replay import ReplayServer

        try:
            _, entries = read_recording(args.recording)
        except RecordingError as e:
            print(f"mcp-replay: {e}", file=sys.stderr)
            return 2
        server = ReplayServer(entries, mode=args.mode, strict=args.strict,
                              notifications=args.notifications == "replay", latency=args.latency)
        return server.serve(sys.stdin.buffer, sys.stdout.buffer)
    if args.command == "inspect":
        from mcp_replay.inspect import summarize
        from mcp_replay.recording import RecordingError, read_recording

        try:
            header, entries = read_recording(args.recording)
        except RecordingError as e:
            print(f"mcp-replay: {e}", file=sys.stderr)
            return 2
        sys.stdout.write(summarize(args.recording, header, entries))
        return 0
    if args.command == "redact":
        from mcp_replay.recording import RecordingError
        from mcp_replay.redact import redact_file

        try:
            counts = redact_file(args.recording, args.output, args.key, args.pattern)
        except (RecordingError, ValueError, OSError) as e:
            print(f"mcp-replay: {e}", file=sys.stderr)
            return 2
        labels = [*args.key, *(f"pattern#{i}" for i in range(1, len(args.pattern) + 1))]
        detail = ", ".join(f"{k}: {counts[k]}" for k in labels if counts[k])
        total = sum(counts.values())
        print(f"mcp-replay: redacted {total} values{f' ({detail})' if detail else ''} "
              f"-> {args.output}", file=sys.stderr)
        return 0
    return 0
