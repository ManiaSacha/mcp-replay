"""A tiny stdlib MCP server for tests: newline-delimited JSON-RPC over stdio.

Tools:
  echo  {"text": str}       -> returns the text
  add   {"a": num, "b": num} -> returns the sum, and first sends a notifications/message
  big   {"size": int}       -> returns a text payload of `size` characters
  fail  {}                  -> returns a tool result with isError: true
  crash {"code": int}       -> exits immediately without answering

Flags:
  --noise   print a non-JSON line on stdout before serving
"""

from __future__ import annotations

import json
import sys

PROTOCOL_VERSION = "2025-06-18"

TOOLS = [
    {"name": "echo", "description": "Echo the given text.",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}},
    {"name": "add", "description": "Add two numbers.",
     "inputSchema": {"type": "object",
                     "properties": {"a": {"type": "number"}, "b": {"type": "number"}}}},
    {"name": "big", "description": "Return a large text payload.",
     "inputSchema": {"type": "object", "properties": {"size": {"type": "integer"}}}},
    {"name": "fail", "description": "Always returns a tool error.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "crash", "description": "Exit the server process.",
     "inputSchema": {"type": "object", "properties": {"code": {"type": "integer"}}}},
]


def send(msg: dict) -> None:
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def text_result(text: str, is_error: bool = False) -> dict:
    result: dict = {"content": [{"type": "text", "text": text}]}
    if is_error:
        result["isError"] = True
    return result


def call_tool(name: str, args: dict) -> dict:
    if name == "echo":
        return text_result(str(args.get("text", "")))
    if name == "add":
        send({"jsonrpc": "2.0", "method": "notifications/message",
              "params": {"level": "info", "data": "adding"}})
        return text_result(str(args["a"] + args["b"]))
    if name == "big":
        return text_result("x" * int(args.get("size", 0)))
    if name == "fail":
        return text_result("something went wrong", is_error=True)
    if name == "crash":
        sys.exit(int(args.get("code", 3)))
    raise KeyError(name)


def handle(msg: dict) -> dict | None:
    method, msg_id, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if "id" not in msg:  # notification: no response
        return None
    if method == "initialize":
        result = {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}, "logging": {}},
                  "serverInfo": {"name": "fake-server", "version": "1.0.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        try:
            result = call_tool(params.get("name"), params.get("arguments") or {})
        except KeyError:
            return {"jsonrpc": "2.0", "id": msg_id,
                    "error": {"code": -32602, "message": f"Unknown tool: {params.get('name')}"}}
    else:
        return {"jsonrpc": "2.0", "id": msg_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def main() -> None:
    if "--noise" in sys.argv:
        print("fake-server starting up (not JSON)", flush=True)
    for line in sys.stdin:
        if not line.strip():
            continue
        response = handle(json.loads(line))
        if response is not None:
            send(response)


if __name__ == "__main__":
    main()
