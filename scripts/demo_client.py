"""A minimal MCP stdio client used by the README demo.

Usage: python demo_client.py [--add A B] -- SERVER_CMD [ARGS...]

Connects to the server command, lists its tools and calls `add`. Point it at a
real server, at `mcp-replay record ... -- server`, or at `mcp-replay replay`.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--add", nargs=2, type=int, default=[2, 40], metavar=("A", "B"))
    parser.add_argument("server", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    server = args.server[1:] if args.server[:1] == ["--"] else args.server
    proc = subprocess.Popen(server, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    next_id = 0

    def rpc(method: str, params: dict | None = None) -> dict:
        nonlocal next_id
        next_id += 1
        msg = {"jsonrpc": "2.0", "id": next_id, "method": method, "params": params or {}}
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
        while True:
            reply = json.loads(proc.stdout.readline())
            if reply.get("id") == next_id:
                return reply

    init = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                              "clientInfo": {"name": "demo-client", "version": "1.0"}})["result"]
    proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
    info = init["serverInfo"]
    print(f"connected to {info['name']} {info['version']}", flush=True)
    tools = [t["name"] for t in rpc("tools/list")["result"]["tools"]]
    print(f"tools: {', '.join(tools)}", flush=True)
    a, b = args.add
    reply = rpc("tools/call", {"name": "add", "arguments": {"a": a, "b": b}})
    if "error" in reply:
        print(f"add({a}, {b}) -> error: {reply['error']['message']}", flush=True)
    else:
        print(f"add({a}, {b}) -> {reply['result']['content'][0]['text']}", flush=True)
    proc.stdin.close()
    code = proc.wait()
    return 1 if "error" in reply else code


if __name__ == "__main__":
    sys.exit(main())
