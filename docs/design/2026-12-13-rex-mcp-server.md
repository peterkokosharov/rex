# rex mcp-server: rex serves its tools over MCP

Status: design, 2026-12-13. Nothing is built; `rex mcp-server` today says "not implemented yet" and exits 2.
Owner request: `rex mcp-server [--port N] [--stdio]`; any MCP client (Claude Code, goose, another rex) uses rex's
CURRENT tools (the same registry and the same permission layer `rex rt` uses). Owner rule: a THIN layer: map the
tool registry to MCP `tools/list` and `tools/call`; no new HTTP server, no new protocol library.

Main topic: SAFETY. Nobody sits at the keyboard of a remote caller, so the default is read-only and every wider
power is an explicit flag.

## 1. What is reused (checked 2026-12-13)

| Need | Reused piece | Where |
|---|---|---|
| The tools and their schemas | `rt.parts.default_tools(gate)`: `FileOpsTool` (operations read, write, edit, list, glob, grep), `EditTool`, `BashTool`, `GitTool`, `WebFetchTool`, `WebSearchTool`; `Tool.name`, `Tool.description`, `Tool.schema` (`ToolSchema.to_openai()`), `Tool.execute(**kwargs)` | `ai_runtime_rex/rt/parts.py`, `rexlib/tools/base.py` |
| The permission layer | `rt.parts.rex_gate(workspace)`: `PermissionGate.from_config`: the user's deny/ask/allow rules and hooks; `gate.check(name, args, tool)` returns `GateDecision(allowed, reason, source)`; source `"user"` = "would ask" | `core/agent/gate.py` |
| Running a tool with a timeout | `rexlib.tools.executor.ToolExecutor` (timeout per call, cancel) | `rexlib/tools/executor.py` |
| JSON-RPC and MCP shapes | the existing MCP CLIENT: `core/mcp/__init__.py` knows the messages (`initialize` with `protocolVersion 2024-11-05`, `notifications/initialized`, `tools/list` with cursor, `tools/call`), the newline-delimited stdio framing (`StdioTransport`), the HTTP POST transport that accepts JSON or SSE replies (`HttpTransport`), and `tool_result_text` for the result shape. The server writes the mirror image. | `core/mcp/__init__.py` |
| HTTP transport | `kikolib.server`: `App`, `route`, `before`, `after`, `JsonResponse`, `HTTPError`, `serve`/`Server` with `max_body`, `max_connections`, `idle_timeout`, `drain_seconds`, `allowed_hosts`, Host check, Origin refusal | shipped with rex |
| Token and auth helper | the one shared with `rex llmproxy` (`ai_runtime_rex/cli/netauth.py`, design in `2026-12-13-rex-llmproxy.md` section 5) | new, small, shared |
| Existing related plan | `rex tool serve` (stage 4 of `2026-11-30-tools-and-plugins-plan.md`): a stdio MCP server for ONE tool package. `rex mcp-server` serves rex's built-in tool set; both share the same server loop module (`ai_runtime_rex/tools/mcp_serve.py` in that plan), so write it once. | plan section 2.6 |

Not copied: `scripts/cgw/server.py`, the ACP server (`core/acp/server.py`: it drives rex's `--jsonl` child per
session; MCP is different, tools only, no model, no conversation).

## 2. Decision: one small server loop, two transports

A module `ai_runtime_rex/cli/mcpserve.py` (target ~110 lines, ~70 without the HTTP part):

- `handle(msg) -> reply dict | None`: pure function from one JSON-RPC message to its reply (None for
  notifications). Methods: `initialize` (answers protocol version 2024-11-05, capabilities `{"tools": {}}`,
  serverInfo `rex-mcp`), `notifications/initialized` (ignored), `ping`, `tools/list`, `tools/call`; anything else
  gives JSON-RPC error -32601. No resources, no prompts, no sampling.
- **stdio** (`--stdio`): read one JSON line from stdin, `handle`, write one JSON line to stdout. stdout carries
  protocol only; logs go to stderr. Same framing the existing client expects, so a loopback test with the existing
  `StdioTransport` and `MCPClient` is the first test.
- **HTTP** (`--port N`): `kikolib.server.App` with `POST /mcp` (body = one JSON-RPC message; reply
  `application/json`; for a notification 202 with no body), `GET /mcp` gives 405 (no server-to-client stream; the
  MCP "streamable HTTP" spec allows that), `GET /health`. No SSE needed because a tool call returns one result.
  Tool calls can be slow, so the handler runs inside kikolib's per-connection thread.
- Exactly one of `--stdio` / `--port` is required; neither gives usage and exit 2.

## 3. Tools exposed, and the safety ladder

Default (no flag): READ-ONLY set, and nothing else.

| Level | Flag | Tools offered | Notes |
|---|---|---|---|
| 0 read-only (default) | none | `fileops` narrowed to operations `read`, `list`, `glob`, `grep` | the schema's `operation` enum is cut to those four in `tools/list` and ALSO enforced at call time (a client that sends `write` anyway gets an error, not a gate question) |
| 1 network | `--allow-network` | + `webfetch`, `websearch` | egress to the internet, so off by default (a prompt-injected client can use it to exfiltrate what it read) |
| 2 write | `--allow-write` | + `fileops` write/edit operations, `edit` | inside workspace confinement |
| 3 shell | `--allow-shell` | + `bash`, `git` | the gate "always asks" for bash (rex's own rule); see 4 |

Flags add up; `--allow-shell` does not imply `--allow-write`. `git` is level 3 because `commit`, `push`, `reset` are
writes and there is no read-only subset of its schema today (open question 3). The tool list a client sees is
exactly the allowed set, with rex's descriptions; names are the plain tool names (clients show them as
`mcp__rex__fileops` in Claude Code).

Workspace: `--workspace DIR` (default: the current folder) is the root, passed to `rex_gate(workspace)`; paths
outside it are refused by the gate's path rules (workspace confinement and the user's deny list, for example
`.env`, `.git`, keys).

## 4. Guard and permission rules: no human, so "ask" means "deny"

Every `tools/call` goes through the same gate as `rex rt`:
`decision = gate.check(name, args, tool)`. In `rex rt` a result with `source == "user"` means "ask the person". There is
nobody to ask here, so the server maps it like the ACP server and `rex rt` in a pipe do: ask becomes DENY, answered as an MCP
tool result with `isError: true` and the reason. Deny rules, hooks and the allow rules of the user's config apply
unchanged. Consequences, said plainly:
- With default rules, read operations inside the workspace are allowed; `bash` always asks, so over MCP it is
  denied unless the user's own config has allow rules that cover the command (rex's bash rules never allow a bare
  pattern for arbitrary commands, see gate.py line ~154). So `--allow-shell` alone makes bash AVAILABLE, not
  unrestricted: each command still has to pass rex's rules.
- The check happens on every call, with the real arguments, after the call is parsed and before anything runs.
- The gate's hooks fire as in `rex rt` (the user's own policy scripts).
- Guard container: `rex rt` runs tools in the Docker guard by default (`cli.unsafe_local_tools` false) and
  locally only with the dev flag. `default_tools` today builds LOCAL tools (`unsafe_local_tools` True). For the
  MCP server the safe default is the same as `rex rt`'s today (local, behind the gate), and `--allow-shell`
  with `--guard` (route bash/write through the Docker guard when available) is a later step (S6). Open question 4.

## 5. Auth and exposure (owner's model, same as llmproxy)

1. **Local:** stdio needs no token (the client started the process; the pipe is the trust boundary). HTTP binds
   `127.0.0.1`; token required unless `--no-auth`, which is accepted ONLY for a loopback host and refused with a
   non-loopback `--host` (exit 2).
2. **Remote:** `--host 0.0.0.0` or a LAN address REQUIRES the token: generated on first start in
   `<rex state dir>/mcp-token` (0600; on Windows `icacls` user-only, guarded; refuse remote start if the
   permissions cannot be set), env `REX_MCP_TOKEN` wins. Clients send `Authorization: Bearer <token>`
   (Claude Code: `claude mcp add --transport http rex http://HOST:PORT/mcp --header "Authorization: Bearer ..."`).
   Constant-time compare, 5 failures per minute per IP then 429, token printed only by `rex mcp-server --show-token`,
   never logged. A different token file from llmproxy's: a leaked model-proxy token must not give file access.
3. kikolib's Host check and Origin refusal stay on (no browser page can call it; no CORS headers at all);
   `--allowed-host NAME` for a reverse proxy name.
4. TLS: none in kikolib; v1 recommends an SSH tunnel (`ssh -L PORT:127.0.0.1:PORT host`, server stays on loopback)
   or a TLS reverse proxy. Same as llmproxy design section 5.
5. **Remote + write or shell: refused.** If `--host` is not loopback, `--allow-write` and `--allow-shell` are
   refused at start (exit 2, one line: "write and shell over a remote link are not allowed; use an SSH tunnel and
   keep the server on 127.0.0.1"). Reason: without TLS the token crosses the LAN in clear text, and the token would
   then be a shell on this machine; a tunnel removes the problem and costs the user one command. A
   `--i-know-this-is-remote` override is NOT offered in v1 (it would be used by habit); it can be added when TLS
   exists, as an owner decision (question 2). Remote read-only (and `--allow-network`) is allowed with the token and a
   one-line warning about clear text.

## 6. Limits

- Body: `max_body` 1 MiB (a request is small; file contents go OUT, not in). Concurrency `max_connections` 4 for HTTP;
  tool calls are serialised per workspace by one lock (two clients must not edit the same file at once), so extra
  calls wait, up to the call timeout.
- Call timeout: 60 s default (`--call-timeout S`), bash obeys the tool's own limits; a timed-out call is cancelled
  through `ToolExecutor.cancel` and answers `isError: true`.
- Output size: each result is cut at 256 KiB (`--max-output-kb`) with a visible "[truncated N bytes]" line; the
  client cannot make rex read or print a 2 GB file into the pipe. File `read` keeps its own offset/limit.
- Calls per minute: 120 per client IP (simple counter) to stop a runaway client.
- stdio: one request at a time; EOF on stdin ends the process; a child bash is killed with it (`procutil`).

## 7. Audit log

One JSON line per `tools/call` to `<rex state dir>/mcp-audit.jsonl` (appended, user-only permissions): time,
client IP or "stdio", tool name, the operation, the path or the command word (first word only for bash), the gate
decision with its reason and source, result status, bytes returned, seconds. NEVER file contents, never the whole bash
command line with arguments (they may carry secrets), never tokens, never headers. Same discipline as
`rexlib.gateway.audit`: "never prompts, answers or keys". The log rotates at 5 MB (keeps one old file). Denied
calls are logged too, they are the interesting ones.

## 8. Relation to ACP, to `rex tool serve`, and to a host's own guard

- **ACP bridge** (`core/acp/server.py`): ACP is an editor talking to rex the AGENT (a conversation; rex plans and
  calls tools itself, driving its own model). MCP server is the opposite direction: an external agent is the brain and
  uses rex as a toolbox. They do not share code except the JSON-RPC 2.0 line framing. The ACP bridge answers
  permission questions "deny" until mapped; the MCP server has the same "ask = deny" rule, so behaviour is consistent.
- **`rex tool serve`** (plan stage 4): same MCP loop, different tool source (one package folder). Build the loop
  once (`mcpserve.handle`) and let both commands construct it with a tool list; `rex mcp-server` is "tool source
  = rex's default tools + gate".
- **Claude Code as the client:** Claude Code applies its OWN permission system to `mcp__rex__*` tools (ask or
  allow per tool). When it runs under an outer hook guard, the guard's hooks see the call to the MCP tool as one tool use
  (name and arguments), not what rex does inside. So two policies stack: the outer guard (on the MCP tool call)
  and rex's gate (inner, on the real action). rex's gate does NOT know about the outer guard's rules and the outer guard does not
  see rex's file accesses; the inner confinement therefore matters. Recommendation: for a Claude Code
  session with a guard hook, run `rex mcp-server --stdio` read-only; never give it `--allow-shell` there, because that is a second shell
  that bypasses the outer guard's bash rules (rex's rules are not the guard's). This is a documented limit, not something
  rex can solve (open question 5).
- Not a model proxy: `rex llmproxy` serves models, `rex mcp-server` serves tools. They can run together with
  different tokens.

## 9. Platform

Stdlib plus kikolib, same as llmproxy. stdio on Windows: put stdin/stdout in binary or UTF-8 mode and no CRLF
translation (`force_utf8_stdio` from `core/cli/jsonl_bridge` already exists for `rex rt`; reuse it). Token file
permissions: chmod 0600 versus `icacls`, isolated in the shared helper. Paths in answers use forward slashes
for relative paths, as the tools do now. Linux and macOS: no OS-specific call.

## 10. Test plan (fake MCP client, no network)

1. Loop unit tests on `handle()`: initialize, ping, unknown method (-32601), malformed JSON (-32700), tools/list shows
   exactly the allowed set for each flag combination (read-only default lists only the four read operations).
2. stdio: spawn `python -m ai_runtime_rex.cli.mcpserve --stdio` and drive it with the EXISTING `StdioTransport` +
   `MCPClient` (initialize, list, call); EOF ends it; stdout holds only protocol.
3. HTTP: the existing `HttpTransport` + `MCPClient` against `--port 0`; plus raw `urllib` for 401 (no token), 401
   (wrong token), 403 (Origin header), 403 (bad Host), 405 (GET), 413 (big body), 429 (6 bad tokens).
4. Safety: in default mode `fileops write`, `edit`, `bash`, `git`, `webfetch` cannot be called (not listed, and a direct
   call returns an error); a read of a path outside the workspace and of `.env` is denied by the gate; a symlink out
   of the workspace is denied; with `--allow-shell` bash with no allow rule is denied (ask = deny) and the audit
   line says so; an allowed command runs; a timed-out call is cancelled; oversize output truncated.
5. Refusals: `--no-auth --host 0.0.0.0` exits 2; `--host 0.0.0.0 --allow-write` exits 2; `--host 0.0.0.0` read-only starts and
   needs the token.
6. Audit: a file with a secret string is read; assert the string appears nowhere in the audit file or stderr.
7. Concurrency: two clients, one lock; no interleaved writes.
8. Windows leg: stdio test with a real child process and CRLF check; Linux leg the same.
9. Live check by a human or Haiku runbook: `claude mcp add` against the stdio command in a scratch folder, list and read a
   file, try a write and see it refused.

## 11. Step plan for a writer

- S0: owner answers section 12; design review (Opus).
- S1: shared `netauth.py` (also needed by llmproxy): token file, compare, failed-auth counter; tests.
- S2: `mcpserve.handle` plus stdio transport, read-only set only, gate mapping with ask = deny; tests 1, 2, 4.
- S3: limits (timeout, output cut, lock, rate), audit log; tests 4, 6, 7.
- S4: HTTP transport on kikolib, auth hook, refusals (section 5), `--show-token`; tests 3, 5.
- S5: flags `--allow-network/--allow-write/--allow-shell`, level table, tools narrowing at list AND call; tests.
- S6: wiring in `launch.py` (leaves `PLANNED`, STATUS "works"), help/man/README/WINDOWS.md, drift tests; guard-container option.
- S7: live check with Claude Code and a second rex; independent review (Opus) before any tag.

## 12. Open questions for the owner

1. Default = read-only fileops (read, list, glob, grep) only, network tools off until `--allow-network`: yes/no?
2. Write and shell refused over any non-loopback host in v1 (tunnel instead), no override flag until TLS exists: yes/no?
3. `git` counts as level 3 (shell) because it has no read-only subset today: yes/no? (Alternative: a read-only git subset.)
4. Tools run locally behind the gate in v1 (as `rex rt` does today); Docker-guard routing later: yes/no?
5. Under a host's own guard, document "read-only only" for Claude Code sessions: yes/no?
6. One server loop shared with `rex tool serve` (plan stage 4): yes/no?

Sources: `ai_runtime_rex/cli/launch.py`, `ai_runtime_rex/rt/parts.py`, `ai_runtime_rex/core/mcp/__init__.py`,
`ai_runtime_rex/core/acp/server.py`, `ai_runtime_rex/core/agent/gate.py`, `ai_runtime_rex/core/tools/fileops.py`,
`rexlib/rexlib/tools/*.py` (read 2026-12-13); `kikolib/server.py` 0.3.1 (read 2026-12-13);
`docs/design/2026-11-30-tools-and-plugins-plan.md`, `2026-12-02-cluster-edition.md`, `2026-12-13-rex-llmproxy.md`.
MCP wire details (protocol version 2024-11-05, newline-delimited stdio, JSON-RPC 2.0, streamable HTTP POST) are taken
from rex's own MCP client code, not re-read from the public specification today.
