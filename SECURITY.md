# Security policy

## Supported versions

Only the latest release of mcp-replay receives security fixes.

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub:
**Security → Report a vulnerability** on
[this repository](https://github.com/ManiaSacha/mcp-replay/security/advisories/new).
Do not open a public issue for a security problem.

Include what you found, how to reproduce it, and the version you used. You should
get a first reply within a week.

## Recordings can contain secrets

A recording is a verbatim copy of an MCP session. It can hold API keys, tokens,
personal data or anything else the client and server exchanged.

- Treat recordings like credentials until you have reviewed them.
- Use `mcp-replay redact` before sharing or committing one, then read the result:
  redaction only replaces the keys and patterns you name.
- Never attach an unredacted recording to an issue or a security report.
