# Status of rex_mcp

| Item | State |
|---|---|
| Design | done (spec `2026-12-20-rex-layers-spec.md`, section 2) |
| Built | 0.1.0, moved from `ai_runtime_rex/core/mcp` (stdio and streamable HTTP, tools/resources/prompts, server lists) |
| Reviewed | pending (independent review by a stronger model after step 5) |
| Published | no (PyPI name `rex-mcp`, checked free on 2026-12-20; release comes after an audit) |
| Haiku README run | see CHANGES.md / the commit message of step 5 |

Size: about 0.85k code lines in `rex_mcp/` (budget in `tests/test_app_budget.py`: PACKAGE_BUDGET["rex_mcp"]).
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
