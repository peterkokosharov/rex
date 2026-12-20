<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-sonnet-5-5
Licensed under MIT License
-->

# rex_mcp

A small client for MCP (Model Context Protocol) servers. It starts a server (a child process on stdio, or a URL for
streamable HTTP), does the handshake, lists the server's tools and calls them. Standard library plus `rexlib` only;
no network is needed for the examples and tests.

It returns tools as plain objects (`name`, `description`, `input_schema`, `read_only`) and calls as one function,
`call_tool(name, arguments)`. It knows nothing about any agent's tool class: you wrap them yourself.

- Install (not on PyPI yet): `pip install rex-mcp` later; today use the checkout. Python >= 3.12. Status 0.1.0, alpha.
- Folder in the rex repository: `rex_mcp/` (package `rex_mcp/rex_mcp/`, examples `rex_mcp/examples/`).

## Use it

```python
import sys
from rex_mcp import McpClient, McpServerConfig, tool_result_text

client = McpClient.connect(McpServerConfig(name="demo", command=[sys.executable, "echo_server.py"]))
for tool in client.list_tools():                       # plain descriptions
    print(tool.name, tool.description, tool.input_schema)
text, is_error = tool_result_text(client.call_tool("add", {"a": 2, "b": 3}))   # -> ("5", False)
client.close()
```

| Name | What it does |
|---|---|
| `McpServerConfig(name, command, args, env, transport, url, headers, timeout, init_timeout)` | settings of one server; `transport` is `"stdio"` (default, uses `command`) or `"http"` (uses `url`, `headers`) |
| `McpClient.connect(config, cwd=None)` | start/reach the server and do the handshake; raises `McpError` if it does not answer |
| `client.list_tools()` | list of `MCPTool` (`name`, `description`, `input_schema`, `read_only`) |
| `client.call_tool(name, arguments)` | the raw `tools/call` result; `tool_result_text(result)` flattens it to `(text, is_error)` |
| `client.close()` | stop the server |
| `load_servers(paths)` | read `{"mcpServers": {...}}` JSON files (the Claude Code format), later file wins, disabled servers left out; returns `{name: McpServerConfig}` |
| `McpError` | base of the library's errors (a `RuntimeError`); `McpConfigError` (also a `ValueError`) is a bad server list |

Also there: `client.list_resources()`, `client.list_prompts()`, `client.read_resource(uri)`, `client.get_prompt(name)`,
and `MCPClientManager` (several named servers). Details are in the docstrings.

Good to know: a command that does not exist raises `FileNotFoundError` (an `OSError`), not `McpError`. A tool that
reports a failure is not an exception: check `is_error`. `${VAR}` and `${VAR:-default}` in a server file are
expanded from the environment. Server names may use letters, digits, `-` and single `_` (no `__`).

## Run the examples and the tests

Work from the repository root (the folder that holds `rex_mcp/`, `rexlib/` and `tests/`). First check `python --version` (it must be 3.12 or newer).
Nothing has to be installed for the examples: they find `rex_mcp` and `rexlib` in the checkout themselves.

1. Run the examples, one at a time. Each must finish with exit code 0.

   ```
   python rex_mcp/examples/01_call_a_tool.py
   python rex_mcp/examples/02_load_servers.py
   python rex_mcp/examples/03_errors.py
   ```

   Expected output: `01` prints three `tool:` lines (echo, add, fail) and `add -> 5 (ok)`. `02` prints
   `servers: ['first', 'second']` and two `... -> hi from ...` lines. `03` prints `cannot start: FileNotFoundError`,
   `fail -> this tool always fails | is_error = True` and `bad file: True`.

2. Run the tests (needs `pytest`; if `python -m pytest --version` fails, run `python -m pip install pytest` first).

   ```
   python -m pytest tests/test_rex_mcp.py tests/test_mcp_client.py tests/test_mcp_hardening.py -q
   ```

   Expected: a line such as `NN passed, 1 skipped` and no `failed` (a few skipped tests are normal: they are for other systems). They take about half a minute.

3. If something fails, report the command, its exit code and the last 20 lines of its output. Do not edit code.

`examples/echo_server.py` is the tiny stdio server the examples talk to; it is plain Python, you can read it in a minute.

## Status

See `STATUS.md` and `CHANGES.md`. Not published yet.
