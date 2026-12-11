# mcp-replay

Record a real MCP (Model Context Protocol) stdio session once, then replay it as a
deterministic mock server. Test agents and clients without real systems, APIs or credentials.

Zero runtime dependencies. Python 3.10+.

> Work in progress: see [PLAN.md](PLAN.md).

```
mcp-replay record -o session.jsonl -- <server command> [args]
mcp-replay replay session.jsonl
mcp-replay inspect session.jsonl
mcp-replay redact session.jsonl -o clean.jsonl --key api_key
```

MIT licensed.
