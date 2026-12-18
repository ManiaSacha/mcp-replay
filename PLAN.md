# mcp-replay — Implementation Plan

Record a real MCP stdio session once, then replay it as a deterministic mock server.
Use it to test agents and clients without real systems, APIs or credentials.

## Constraints

- Python 3.10+, **stdlib only** at runtime. The only dev dependency is `pytest`.
- v0.1 supports the **stdio** transport only. HTTP/SSE goes in the README's "Future" section.
- Recording is a **transparent passthrough**. Bytes are forwarded unchanged. Parsing happens only on a copy, for the log.
- Recordings are JSONL: human-readable and diffable.
- Every failure gives a clear message. An unmatched request shows what was received and the closest recorded candidates.
- About 500–800 lines of source, excluding tests.

## Module layout

```
mcp-replay/
├── pyproject.toml            # setuptools backend, console script `mcp-replay`
├── LICENSE                   # MIT
├── README.md
├── CHANGELOG.md              # step 11
├── PLAN.md
├── .gitignore
├── .github/workflows/ci.yml  # step 10
├── src/mcp_replay/
│   ├── __init__.py           # __version__
│   ├── __main__.py           # `python -m mcp_replay`
│   ├── cli.py                # argparse: record | replay | inspect | redact
│   ├── recording.py          # format: Header, Entry, read/write, validation
│   ├── proxy.py              # record: spawn server, pump both directions, log
│   ├── matching.py           # normalization, exchange index, candidate ranking
│   ├── replay.py             # mock stdio server (match / sequential modes)
│   ├── inspect.py            # summary report
│   └── redact.py             # key / regex scrubbing
└── tests/
    ├── fake_server.py        # stdlib MCP server used by the tests
    ├── conftest.py           # helpers: run CLI as subprocess, JSON-RPC client
    ├── test_cli.py
    ├── test_recording.py
    ├── test_proxy.py
    ├── test_replay.py
    ├── test_inspect.py
    ├── test_redact.py
    └── test_example_client.py  # step 9: shows how a client test uses a recording
```

Each module has one job. `recording.py` is the only module that knows the file format. Every other module works with its `Entry` objects.

## Recording format (v1)

Line 1 is the header. Every following line is one message:

```json
{"mcp_replay": 1, "command": ["python", "server.py"], "recorded_at": "2026-12-10T21:00:00Z"}
{"t": 0.0012, "dir": "c2s", "msg": {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}}}
{"t": 0.0310, "dir": "s2c", "msg": {"jsonrpc": "2.0", "id": 0, "result": {}}}
```

- `mcp_replay` is the format version, an integer. The reader rejects unknown major versions with a clear error.
- `t` is seconds since the proxy started, as a float rounded to the microsecond.
- `dir` is `c2s` (client to server) or `s2c` (server to client).
- `msg` is the JSON-RPC message exactly as parsed. Key order is kept and nothing is normalized at write time.
- If a line on the wire is not valid JSON, it is still forwarded unchanged and logged as `{"t":…, "dir":…, "raw": "<line text>"}`. The recording is never lossy and the proxy never drops data.
- The writer flushes after every line, so a crash leaves a valid file up to the last message.
- The reader reports malformed lines with file and line number (`session.jsonl:14: invalid JSON: …`). It accepts a missing trailing newline and blank lines, and rejects a missing or invalid header.

## Record (`proxy.py`)

`mcp-replay record -o session.jsonl -- cmd args…`

- Spawn the server with `subprocess.Popen`, with binary pipes for stdin and stdout. The server's stderr is inherited and passes straight through; it is not recorded.
- Two **threads** pump data, not asyncio. Each one runs `readline()` on a binary stream, writes the exact bytes to the other side, flushes, then logs a parsed copy. Threads plus `readline()` have no line-length limit (asyncio's StreamReader has a 64 KiB default limit), which covers the "large messages" requirement.
- A single lock guards the log writer. Timestamps come from `time.monotonic()`.
- Shutdown:
  - When the client's stdin reaches EOF, close the server's stdin, wait up to N seconds, then terminate.
  - When the server's stdout reaches EOF or the server crashes, stop pumping, close the log, and exit with the server's exit code. Print a one-line note to stderr if the code is non-zero.
  - SIGINT/SIGTERM are forwarded to the child.
- The output file is opened before the server is spawned, so an unwritable path fails fast.

## Replay (`matching.py` + `replay.py`)

`mcp-replay replay session.jsonl [--mode match|sequential] [--strict] [--notifications replay|skip] [--latency]`

### Building the index

Walk the recording and build a list of **exchanges**:

```
Exchange(method, params, norm_key, response_msg, response_t, request_t, notifications=[s2c notifications that follow the request and come before the next c2s request])
```

- A request is paired with its response by JSON-RPC `id` while walking. A pending map handles interleaved requests. Ids that are reused after completion work because an entry is removed once its response is seen.
- Requests that never got a response (for example, the server crashed) are kept with `response=None`. At replay they produce a clear error: "recorded request never received a response".
- c2s notifications such as `notifications/initialized` and `notifications/cancelled` are not exchanges.

### Normalization

`norm_key = method + "\0" + json.dumps(normalize(params), sort_keys=True, separators=(",", ":"))`

- `normalize` drops `params._meta` (top level only). It carries volatile values such as `progressToken`. Nothing else is touched.
- Missing params, `null` and `{}` are treated as equal.
- Normalization runs only at match time. Recordings are never rewritten.

### Matching

- **match** (default): the first unused exchange with an equal `norm_key` is used and marked consumed. If all matches are already consumed, the **last** match is reused, so the replay can be called repeatedly.
- **sequential**: the next unconsumed c2s request in recording order must have an equal `norm_key`. Otherwise it is a mismatch, and the error shows the expected request against the received one.
- **id rewriting**: the response is copied with `id` set to the incoming request's id, of any type (int, string). Everything else is byte-for-byte the recorded content.
- **Special methods**:
  - `initialize` always matches the recorded `initialize` regardless of params, because clientInfo and protocolVersion differ between clients. If none was recorded, it is an error.
  - `ping` returns `{}` if no ping was recorded.
  - Incoming notifications are accepted silently.
- **Server notifications**: with `--notifications replay` (the default), the notifications recorded after a request are written in their recorded order relative to its response (before or after it). With `skip`, they are omitted.
- **Latency**: `--latency` sleeps `response_t - request_t` before responding. By default the response is instant.

### Unmatched requests

- Response: a JSON-RPC error with code `-32000`, message `mcp-replay: no recorded response for <method>`, and `data` with `{received, candidates}`.
- A multi-line explanation also goes to stderr:

  ```
  mcp-replay: no match for tools/call (request id 7)
    received: {"name":"get_weather","arguments":{"city":"Pariss"}}
    closest recorded:
      1. tools/call {"name":"get_weather","arguments":{"city":"Paris"}}  (similarity 0.97)
      2. tools/call {"name":"get_weather","arguments":{"city":"Berlin"}} (similarity 0.85)
  ```

- Candidates are ranked with the same method first, then by `difflib.SequenceMatcher` ratio on the canonical params JSON. The top 3 are shown.
- `--strict` prints the same report, sends the error response, then exits with code 1 so the test run fails loudly.

## Inspect (`inspect.py`)

`mcp-replay inspect session.jsonl` prints:

- The header: command and recorded time. Duration, message counts by direction.
- Server info and protocolVersion from the `initialize` result. Capabilities keys.
- Tools from `tools/list` results: name and first line of the description.
- A table of calls per tool from `tools/call` `params.name`. Other methods are counted too.
- Errors: JSON-RPC error responses, `result.isError == true` tool results, unanswered requests, and `raw` (non-JSON) lines.

`--json` (machine-readable output) is **not** in scope unless you want it.

## Redact (`redact.py`)

`mcp-replay redact in.jsonl -o out.jsonl --key api_key --key token --pattern 'sk-[A-Za-z0-9]+'`

- `--key K`: any dict key equal to K, compared case-insensitively at any depth of `msg`, has its value replaced by `"[REDACTED]"`.
- `--pattern RE`: every substring of a string value that matches RE is replaced by `[REDACTED]`. This applies at any depth and to `raw` lines.
- Both are also applied to the header's `command` list, because people put tokens in argv.
- The original file is never modified. If `-o` resolves to the same path as the input, the command refuses. Output is written to a temporary file in the same directory, then `os.replace`d, so it is atomic.
- A summary goes to stderr: `redacted 4 values (api_key: 2, pattern#1: 2)`.
- **Replay interaction**: if a request was redacted, a live client will send the real value and fail to match. Proposal: during matching, a recorded string value of exactly `"[REDACTED]"` acts as a wildcard for that field. This is small, explicit, and documented. **Needs your OK**, see the open questions.

## Edge cases checklist

| Case | Handling |
|---|---|
| Message > 64 KiB / multi-MB | thread + `readline()`, tested with a 5 MB payload |
| Non-JSON line on stdout (a misbehaving server printing logs) | forwarded unchanged, logged as `raw` |
| Server crashes mid-session | log closed cleanly, exit code propagated, pending requests reported by `inspect` |
| Client closes stdin | server stdin closed, graceful wait, then terminate |
| Interleaved / concurrent requests | pairing by id via pending map |
| Reused ids | entry removed from the pending map when its response arrives |
| String vs int ids | rewritten to the incoming id unchanged |
| `_meta.progressToken` differs between runs | ignored by normalization |
| JSON-RPC batch arrays | recorded as-is, rejected at replay with a clear "batches not supported" error. They were removed from MCP in 2025-06-18 |
| Server→client requests (sampling, roots/list, elicitation) | recorded; **not replayed in v0.1**: listed under Limitations |
| Truncated last line after a crash | reader reports it with its line number. The writer flushes whole lines, so this only happens with hand edits |
| Unknown format version | clear error naming the supported version |
| Windows | should work (binary pipes, threads), but CI runs Linux only. Noted in Limitations |

## Testing strategy

- `tests/fake_server.py` is a tiny stdlib MCP server. It implements `initialize`, `tools/list`, and the `tools/call` tools `echo`, `add`, `big` (a configurable payload size) and `crash` (exits mid-request). It also emits a `notifications/message` log notification for one tool.
- End-to-end tests run the real CLI with `sys.executable -m mcp_replay` as a subprocess. Nothing is mocked.
- Round trip: record a session against the fake server, replay it, send the same requests in a different order, and assert the responses are identical apart from `id`.
- Every step ends with `pytest` green before it is committed.

## Step list

Each step is one commit (conventional message) followed by `git push` to `main`. After each push I give you a 2–3 line summary, then wait for "next".

0. **Plan**: this file. `docs: add implementation plan`
1. **Scaffold**: pyproject (console script, src layout), MIT LICENSE, .gitignore, README stub, CLI with `--help`/`--version`, one smoke test. `chore: scaffold package and CLI`
2. **Recording format**: `recording.py` reader and writer with a versioned header, tests including malformed lines. `feat: add JSONL recording format`
3. **Fake MCP server**: `tests/fake_server.py` plus a sanity test. `test: add fake MCP server for tests`
4. **Record**: `proxy.py` and the `record` command, end-to-end tests (normal run, crash, 5 MB message, non-JSON line). `feat: add record command (stdio proxy)`
5. **Replay (match mode)**: `matching.py` and `replay.py`, id rewriting, normalization, unmatched errors with candidates, round-trip test. `feat: add replay command (match mode)`
6. **Replay extras**: sequential mode, `--strict`, notifications, `--latency`. `feat: add sequential mode, strict, notifications and latency to replay`
7. **Inspect**: `inspect.py` and tests. `feat: add inspect command`
8. **Redact**: `redact.py` and tests, including that the original is unchanged and the same-path guard works. `feat: add redact command`
9. **Docs**: full README (quickstart, before/after, format spec, limitations, Future) and the pytest example. `docs: write README and client test example`
10. **CI**: GitHub Actions matrix for 3.10–3.13, confirmed with `gh run list` / `gh run watch`. `ci: run tests on Python 3.10-3.13`
11. **Release prep**: CHANGELOG, version 0.1.0, tag `v0.1.0`. The tag is pushed **only after your approval**. No PyPI. `chore: prepare 0.1.0 release`

## Open questions (defaults in bold)

1. **Redacted-value wildcard in matching**: **yes**, as described above.
2. Build backend: **setuptools** (most widely available) or hatchling.
3. Linting (ruff) in CI: **no**, pytest only, to stay in scope.
4. CI OS matrix: **ubuntu only** or also macOS and Windows.
