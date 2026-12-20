# Changes

## 0.1.0 (unreleased)

First cut: the MCP client of the rex app moved out of `ai_runtime_rex.core.mcp` into this library, behaviour
unchanged. New: `McpClient.connect(config)`, `load_servers(paths)`, `McpError` (base of the library's errors),
the names `McpServerConfig` / `McpClient` (the `MCP*` spellings still work), `examples/`.
Not published yet.
