# Status of rex_mcp

| Item | State |
|---|---|
| Design | done (spec `2026-12-20-rex-layers-spec.md`, section 2) |
| Built | 0.1.0, moved from `ai_runtime_rex/core/mcp` (stdio and streamable HTTP, tools, server lists) |
| Reviewed | pending (independent review by a stronger model after step 5) |
| Published | release prepared (workflow `publish-rex-mcp.yml`, tag `rex-mcp-v0.1.0` after `rexlib-py` 0.9.1 is on PyPI; PyPI name `rex-mcp` checked free on 2026-12-20) |
| Haiku README run | 2026-12-20, Haiku (`claude -p --model haiku`, README path only, no edits): the three examples exit 0 and `python -m pytest tests/test_rex_mcp.py tests/test_mcp_client.py tests/test_mcp_hardening.py -q` gives 67 passed, 1 skipped |

Size: 608 code lines in `rex_mcp/` (budget in `tests/test_app_budget.py`: PACKAGE_BUDGET["rex_mcp"]).
Known limits: no SSE or websocket transport; no server-to-client requests except `ping`; no async API.

## Lines before / after step 5 (code lines, `python tools/line_report.py`)

| Package | Before | After |
|---|---|---|
| rex_mcp | 481 | 683 |
| rex_rt | 8351 | 8332 |
| rex_cli | 3223 | 3125 |
| all | 30607 | 30692 |

The library grew by the file-list reader and entry parser that left `rex_cli` (cliconfig) and `rex_rt` (mcp_tool),
plus `McpClient.connect`, `load_servers`, `McpError` and the package exports. Spec budget for rex_mcp: 0.9k.

## After the review cuts (2026-12-20)

rex_mcp 683 -> 608 code lines (`python tools/line_report.py`), rex_rt 8332 -> 8329. Removed: the unused resources/prompts API
(`list_resources`, `list_prompts`, `read_resource`, `get_prompt`, `MCPResource`, `MCPPrompt`), `get_mcp_manager`, the
abstract `receive()` and its stubs. One name per class (`McpClient`, `McpServerConfig`, `McpTool`, `McpTransport`,
`McpClientManager`); the old `MCP*` spellings live only in the rex shim `ai_runtime_rex/core/mcp/__init__.py`. No app
names in the library (warning prefix `rex-mcp:`, `clientInfo` name `rex-mcp`).
