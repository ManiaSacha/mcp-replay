# mcp-replay

Record a real [MCP](https://modelcontextprotocol.io) session once, then replay it as a
deterministic mock server. Test agents and MCP clients without hitting real systems, APIs or
credentials.

- **Zero runtime dependencies.** Python 3.10+ standard library only.
- **Transparent recording.** The proxy forwards bytes unchanged; it never modifies traffic.
- **Plain JSONL recordings.** Human-readable, diffable, easy to review in a pull request.
- **Clear failures.** An unmatched request shows what was received and the closest recorded
  requests.

v0.1 supports the **stdio** transport.

![mcp-replay demo: record a session, inspect it, replay it, and a clear error for an unrecorded request](https://raw.githubusercontent.com/ManiaSacha/mcp-replay/main/docs/demo.gif)

## Install

From [PyPI](https://pypi.org/project/mcp-replay/):

```bash
pip install mcp-replay
```

Or, to get the `mcp-replay` command in its own isolated environment:

```bash
pipx install mcp-replay
```

## 30-second quickstart

**1. Record.** Put `mcp-replay record` in front of the real server command, wherever your
client launches it (your MCP client config, a test, a script):

```bash
mcp-replay record -o session.jsonl -- npx -y @modelcontextprotocol/server-everything
```

Use the client as usual. Every JSON-RPC message in both directions is logged to
`session.jsonl`.

**2. Check what you got, and scrub secrets before committing:**

```bash
mcp-replay inspect session.jsonl
mcp-replay redact session.jsonl -o tests/fixtures/session.jsonl --key api_key --key authorization
```

**3. Replay.** Point the client at the recording instead of the real server:

```bash
mcp-replay replay tests/fixtures/session.jsonl
```

The client gets the recorded answers back, with no network, real server or credentials.

## Before / after

A client test that talks to the real server needs that server installed, its API key, and the
network, and can break when upstream data changes:

```python
# before
bot = WeatherBot(["weather-mcp-server"], env={"WEATHER_API_KEY": os.environ["WEATHER_API_KEY"]})
assert bot.forecast("Paris") == "sunny"   # flaky: depends on the real weather API
```

With a recording, the same test runs anywhere, offline, in milliseconds, and gives the same
result every time:

```python
# after
bot = WeatherBot(["mcp-replay", "replay", "tests/fixtures/weather.jsonl", "--strict"])
assert bot.forecast("Paris") == "sunny"   # deterministic: answered from the recording
```

[`tests/test_example_client.py`](https://github.com/ManiaSacha/mcp-replay/blob/main/tests/test_example_client.py) is a complete, runnable pytest
example of this pattern, using [`tests/fixtures/fake_server.jsonl`](https://github.com/ManiaSacha/mcp-replay/blob/main/tests/fixtures/fake_server.jsonl).

## Commands

### `record`

```
mcp-replay record -o FILE -- SERVER_CMD [ARGS...]
```

Spawns the server, forwards stdin/stdout both ways byte-for-byte, and logs a parsed copy of
each line. The server's stderr passes straight through and is not recorded. `record` exits
with the server's exit code and forwards SIGINT/SIGTERM to it. The file is flushed after every
message, so a crash still leaves a valid recording. New recording files are created readable by
their owner only (mode 600), since they may hold credentials.

### `replay`

```
mcp-replay replay FILE [--mode match|sequential] [--strict]
                       [--notifications replay|skip] [--latency]
```

A mock stdio server that answers requests from the recording:

- **Matching.** A request matches a recorded request with the same method and the same
  params. Key order is ignored, missing params equal `{}`, and the top-level `_meta` (progress
  tokens and the like) is ignored. `initialize` matches by method alone, since client info and
  protocol version differ between clients. A recorded value of `"[REDACTED]"` matches any value.
- **ids.** The recorded response is sent back with its `id` rewritten to the incoming request's
  id.
- **`--mode match`** (default): order-independent. Each request uses the first recorded match
  not used yet; once all are used, the last match is reused, so repeated calls keep working.
- **`--mode sequential`**: requests must arrive in recorded order.
- **Unmatched requests** get a JSON-RPC error (code `-32000`) whose `data` holds the received
  request and the closest candidates. The same report goes to stderr:

  ```
  mcp-replay: no match for tools/call (request id 7)
    received: {"arguments":{"a":2,"b":41},"name":"add"}
    closest recorded:
      1. tools/call {"arguments":{"a":2,"b":40},"name":"add"}  (similarity 0.98)
      2. tools/call {"arguments":{"text":"hello"},"name":"echo"}  (similarity 0.73)
  ```

- **`--strict`**: after sending that error, exit with code 1, so a test fails loudly.
- **Notifications.** Server notifications recorded around a response (for example, log
  messages) are replayed in their recorded order. `--notifications skip` drops them. Client
  notifications such as `notifications/initialized` are accepted silently.
- **`--latency`** waits as long as the real server took. The default is to answer instantly.
- `ping` is always answered, even if none was recorded.

### `inspect`

```
mcp-replay inspect FILE
```

Prints the server command, duration, message counts, server info and capabilities, the tools
listed, requests by method, calls per tool, and errors: JSON-RPC errors, tool results with
`isError: true`, requests that never got a response, and non-JSON lines.

```
Server
  name:         fake-server 1.0.0
  protocol:     2025-06-18
  capabilities: logging, tools

Calls per tool
  add   1
  echo  1
```

### `redact`

```
mcp-replay redact FILE -o OUT [--key NAME ...] [--pattern REGEX ...]
```

Writes a copy with sensitive values replaced by `"[REDACTED]"`:

- `--key NAME`: the value of every object key with this name, at any depth, whatever its type.
  Names compare case-insensitively, with `-` and `_` treated alike, so `--key api_key` also
  catches `API-KEY`. Strings that themselves hold JSON, as MCP tool results often do, are
  searched too.
- `--pattern REGEX`: every match inside any string, including non-JSON lines.
- Both also apply to the recorded server command (`--token X`, `--token=X`).

The input file is never modified: `redact` refuses an output path that resolves to the input,
and writes the output atomically. Because a recorded `"[REDACTED]"` matches any value at
replay, a client can still send its real key and get the recorded answer.

Redaction only replaces what you name. Review a recording (`inspect`, or just read it) before
committing it.

## Recording format (version 1)

UTF-8 JSONL. The first line is a header; each following line is one message, in the order the
proxy saw it.

```json
{"mcp_replay": 1, "command": ["python", "server.py"], "recorded_at": "2026-12-21T20:18:55Z"}
{"t": 0.000492, "dir": "c2s", "msg": {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}}}
{"t": 0.01863, "dir": "s2c", "msg": {"jsonrpc": "2.0", "id": 0, "result": {}}}
{"t": 0.02101, "dir": "s2c", "raw": "server printed something that is not JSON"}
```

| Field | Meaning |
|---|---|
| `mcp_replay` | Format version (integer). Readers reject versions they do not know. |
| `command` | The server command line that was recorded. |
| `recorded_at` | UTC start time, ISO 8601. |
| `t` | Seconds since recording started (monotonic clock, microsecond precision). |
| `dir` | `c2s` (client to server) or `s2c` (server to client). |
| `msg` | The JSON-RPC message exactly as received, key order preserved. |
| `raw` | Used instead of `msg` when a line was not valid JSON. It was still forwarded. |

Blank lines are ignored. Recordings are meant to be edited by hand: delete an exchange, change
a result, or write one from scratch.

## Limitations

- stdio transport only.
- Requests the server sends to the client (`sampling/createMessage`, `roots/list`,
  elicitation) are recorded but not replayed.
- JSON-RPC batches are recorded but rejected at replay. MCP dropped batching in 2025-06-18.
- Matching is exact apart from the normalizations above: no fuzzy matching, and no way to
  ignore other volatile fields except by redacting them.
- Server notifications sent before the first request are not replayed.
- Tested on Linux in CI. macOS should work; Windows is untested.

## Future

- HTTP / SSE (Streamable HTTP) transport for record and replay.
- Replaying server-to-client requests.
- Configurable ignore rules for volatile params (timestamps, request ids).
- `inspect --json` for machine-readable summaries.
- A pytest plugin or fixture helper.

## Development

```bash
pip install -e ".[dev]"
pytest
```

Tests drive the real CLI against a small stdlib MCP server in
[`tests/fake_server.py`](https://github.com/ManiaSacha/mcp-replay/blob/main/tests/fake_server.py).

The demo above is rendered from real runs of those commands. To regenerate it
(Pillow is needed only for this, not by mcp-replay itself):

```bash
pip install -e . pillow
python scripts/make_demo_gif.py
```

## License

MIT
