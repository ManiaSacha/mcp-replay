# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [0.1.1] - 2026-12-25

### Security

- `redact --key` now also redacts keys inside strings that hold JSON, as MCP
  tool results usually do. Previously such values were left in place and the
  command reported 0 redactions.
- New recordings are created readable by their owner only (mode 600), since they
  may contain credentials.
- `inspect` and replay's stderr reports show terminal control characters from
  recorded data as `\xNN` instead of passing escape sequences to the terminal.

### Fixed

- `record` no longer deletes an existing file at the output path when the server
  command fails to start.

### Changed

- README links and the demo image use absolute URLs so they work on PyPI; the
  package lists Repository, Issues and Changelog URLs.
- License metadata uses the SPDX `license = "MIT"` form.
- Added a security policy, and hardened CI (no persisted checkout credentials,
  Dependabot for GitHub Actions).

## [0.1.0] - 2026-12-24

First release. Python 3.10+, no runtime dependencies, stdio transport.

### Added

- `record`: transparent stdio proxy that spawns an MCP server, forwards traffic
  byte-for-byte in both directions and logs every message with direction and
  timestamp. Propagates the server's exit code and forwards SIGINT/SIGTERM.
- `replay`: mock stdio server answering from a recording.
  - Matching by method + normalized params (key order, missing params and
    top-level `_meta` ignored; `initialize` matched by method).
  - Response ids rewritten to the incoming request id.
  - `--mode match` (order-independent, default) and `--mode sequential`.
  - `--strict` to exit with code 1 on the first unanswerable request.
  - Unmatched requests return a JSON-RPC error and a stderr report with the
    closest recorded candidates.
  - Server notifications replayed in recorded order, or skipped with
    `--notifications skip`.
  - `--latency` to reproduce recorded response timing.
- `inspect`: summary of server info, tools listed, requests by method, calls per
  tool and errors.
- `redact`: writes a copy with values scrubbed by key name or regex, including
  the recorded server command; never modifies the input. A recorded
  `"[REDACTED]"` value matches any value at replay.
- Versioned JSONL recording format (version 1), documented in the README.

[0.1.1]: https://github.com/ManiaSacha/mcp-replay/releases/tag/v0.1.1
[0.1.0]: https://github.com/ManiaSacha/mcp-replay/releases/tag/v0.1.0
