# Changes

## 0.1.0 (2026-12-20)

First cut: the MCP client of the rex app moved out of `ai_runtime_rex.core.mcp` into this library, behaviour
unchanged. New: `McpClient.connect(config)`, `load_servers(paths)`, `McpError` (base of the library's errors),
the names `McpServerConfig` / `McpClient` (the old `MCP*` spellings live only in the rex shim `ai_runtime_rex/core/mcp`, not in this library), `examples/`.

Hardening before the first release: a server's JSON-RPC error message is cleaned (no control characters) and cut
at 500 characters; a stdout line over 8 MB (`MAX_LINE`) fails the stdio transport with an `McpError`, a stderr line
is cut at 64 KB; a malformed `tools/list` result raises `McpError` and a broken tool entry is skipped; a `timeout` /
`startup_timeout` in a config file must be a finite number above 0 (else `McpConfigError`); env values become strings.
