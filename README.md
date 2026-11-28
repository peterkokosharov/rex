<!--
Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
LLM: nvidia nemotron ultra, claude-opus-5-5
Licensed under MIT License
-->

# ai-rex (Runtime AI)

A Claude Code-like runtime for OpenAI-compatible models via LiteLLM proxy, built on a modular stdlib-only foundation (`kikolib`) with Docker Guard sandboxing for all tool execution.

> **Renamed to `ai-rex`.** The command, package, config dir (`~/.config/ai-rex`) and env prefix (`AI_REX_`) changed
> to avoid a clash with the Perl tool Rex on Linux. Old names still work as fallbacks. See `docs/RENAME-AI-REX.md`.

---

## What Is Done

### Core Infrastructure (`runtimelib/`)

| Module | Status | Description |
|--------|--------|-------------|
| **CLI Framework** | ✅ Done | REPL + one-shot CLI, ANSI renderer, slash commands, model switching, JSON/no-stream modes |
| **Config System** | ✅ Done | YAML + `.env` + `AI_REX_*` env overrides, nested keys, schema validation |
| **LLM Client** | ✅ Done | `LiteLLMClient` with streaming, tool calls, retry policy, cost tracking |
| **Model Registry** | ✅ Done | 20+ models with kiko.db classification (TEXT/REASONING/EYE/VOICE/MEMORY/AGENT/TOOL/IMAGE/VIDEO/CODE) |
| **Docker Guard** | ✅ Done | JSON-RPC 2.0 over stdio, bash/fs/net/git methods, cgroups, network policies |
| **Tool Framework** | ✅ Done | Base `Tool`, `ToolSchema`, `ToolRegistry`, `ToolExecutor` (timeout, retry) |
| **Concrete Tools** | ✅ Done | `fileops`, `bash`, `git`, `task` (stub), `websearch` (stub) |
| **Agent Loop** | ✅ Done | ReAct pattern with streaming; smart tool_choice (disabled for simple questions, action-keyword detection) |
| **Session Manager** | ✅ Done | JSONL persistence, checkpoints, history reconstruction, wired into AgentLoop |
| **Hooks Engine** | ✅ Done | `HookEngine`, `HookRegistry`, event types (pre/post tool, agent, session, LLM) |
| **Permissions** | ✅ Done | Role-based permissions (ORCHESTRATOR/CODER/TESTER/…), fnmatch matching, ALLOW/DENY/ASK |
| **SandboxManager** | ✅ Done | Git worktree isolation per agent, explicit RW/RO mount resolution, FileMergeLock/RedisMergeLock |
| **REX API** | ✅ Done | `run_agent()`, `spawn_subagent()`, `create_worktree()`, `commit_and_merge()`, `subscribe_hooks()` |
| **Security** | ✅ Done | `InputValidator` (structural validation), `StructuredPromptBuilder` (zone separation), defense-in-depth |
| **MCP Client** | ✅ Done | Stdio transport, initialize, list_tools/resources/prompts, call_tool |
| **Logging/Audit** | ✅ Done | Structured JSON logging, `AuditLogger` for security events |

### Implemented Phases

#### P0 — AgentLoop (Core)
- ReAct pattern with streaming
- Smart tool_choice: disabled for simple questions, enabled for action requests
- Action keyword detection (run, execute, create, write, edit, delete, search, test, build, etc.)

#### P1 — PermissionPolicy
- Role-based permissions (ORCHESTRATOR, ARCHITECT, CODER, TESTER, REVIEWER, RESEARCHER, DEBUGGER)
- fnmatch-based operation/pattern matching
- PermissionResult: ALLOW / DENY / ASK
- PermissionCheckingExecutor wrapper

#### P2 — SandboxManager
- Git worktree isolation per agent
- Docker Guard container with explicit mount resolution (no globs)
- FileMergeLock (fcntl) + RedisMergeLock (distributed)
- Explicit RW/RO mount resolution

#### P3 — REX API
- Dual mode: Vibe Coding (CLI) + Tool Provider (Python API)
- `run_agent()`, `spawn_subagent()`, `create_worktree()`, `commit_and_merge()`
- `subscribe_hooks()` for observability

#### P4 — Session + Hooks
- JSONL session persistence with checkpoints wired into AgentLoop
- HookEngine: SESSION_START, AGENT_START, AGENT_STEP, AGENT_END, TOOL_START, TOOL_END, AGENT_ERROR
- CheckpointManager: automatic checkpoints every N steps

#### P5 — Security (PromptSanitizer)
- InputValidator: structural validation (control chars, zero-width, unicode norm, length, JSON schema)
- StructuredPromptBuilder: zone separation (SYSTEM/CONTEXT/USER/TOOL_OUTPUT)
- Defense-in-depth: structural only, no content filtering

### Documentation (`docs/`)

All documentation is indexed in [`docs/INDEX.md`](docs/INDEX.md) (reading order, current vs historical).

| Document | Status |
|----------|--------|
| [`docs/architecture/role-based-agent-architecture.md`](docs/architecture/role-based-agent-architecture.md) | Design, with a status block against the code |
| [`docs/architecture/gemini-review-procedure.md`](docs/architecture/gemini-review-procedure.md) | How to run an LLM review of the design |
| [`docs/plans/`](docs/plans/) | Plans and design records |
| [`docs/history/`](docs/history/) | Superseded notes, kept for background |

### Key Design Decisions (v0.2.0)

1. **Git Worktrees** — Each subagent gets isolated worktree; only Orchestrator merges to main
2. **Explicit RW Mounts** — Project root read-only; only `.worktrees/{agent_id}/**` and session data mounted RW
3. **Network for Build Tools** — CODER/TESTER/DEBUGGER have `network: bridge` for npm/pip/cargo
4. **Task Recursion Guards** — `max_depth=3`, parent→child role matrix, `CircuitBreaker`
5. **Parallel Sync** — Shared `.worktrees/` directory with read-only cross-agent access
6. **Prompt Injection Protection** — `PromptSanitizer`, context injection rules, system prompt isolation

---

## Plan

### P6 — Orchestrator Pipeline
- Opus → Sonnet → Haiku → Sonnet pipeline execution
- Parallel CODER + TESTER with worktree sync
- Automated PR creation and review

### P7 — Production Hardening
- Web UI for session visualization
- Packaging (pip, docker, deb)
- Documentation site
- CI/CD pipeline

---

## How to Run

### Prerequisites

- Python 3.11+ (the Windows zip installer accepts 3.11; CI tests 3.12 and 3.14; stdlib-only runtime; no pip/venv required for basic CLI)
- **Windows: Git Bash is required** (install Git for Windows from https://git-scm.com/download/win). With
  `--local-tools` rex runs every bash command with Git Bash (`bash -c`), never with cmd.exe; if Git Bash is not
  found the bash tool answers "rex needs Git Bash on Windows: install Git for Windows from
  https://git-scm.com/download/win". Linux and macOS use `bash` (or `/bin/sh`).
- An OpenAI-compatible endpoint that you run or subscribe to (kiko gateway, LiteLLM, a provider). kiko is a separate program and is not bundled with ai-rex. Step-by-step: [docs/CONNECTING-MODELS.md](docs/CONNECTING-MODELS.md).

Example with a local kiko-lite endpoint:

```bash
curl http://127.0.0.1:5000/health
curl http://127.0.0.1:5000/v1/models
```

### Linux / macOS (install.sh)

Needs only `python3` 3.11 or newer (no pip, no venv) and POSIX `sh`; also works on FreeBSD.

```sh
./install.sh                          # into ~/.local/share/ai-rex, wrapper ~/.local/bin/ai-rex
ai-rex --show-config                  # settings in effect and where each one comes from
ai-rex -i "Reply with the single word OK" --no-tools
ai-rex                                # interactive REPL
./uninstall.sh                        # removes the folder and the wrapper
```

- First the installer lists traces of older installs (`~/.config/ai-rex`, hand-made wrappers `~/.local/bin/ai-rex`,
  `ai-rex-acp`, `rx`, `~/.cache/ai-rex`, ...) and removes them after one y/N question (default N; `--yes` for
  scripts, `--keep-old` to skip). A wrapper is removed only when its content shows it runs ai-rex. Docker images
  are listed, never removed. `./uninstall.sh` asks the same question.
- Settings: `~/.local/share/ai-rex/rex.config`, made from `rex.config.example` only when missing (never overwritten).
  The login shell (`$SHELL`) is recorded in its `[tools]` section. See
  [docs/CONNECTING-MODELS.md](docs/CONNECTING-MODELS.md#using-rexconfig).
- After installing it runs `ai-rex --show-config`, checks that the configured endpoint answers (kiko:
  `127.0.0.1:4000`) and, only when `docker` is present, whether the guard image `ai-rex-guard:latest` is built. A
  missing endpoint or image is reported, it does not fail the install.
- If `~/.local/bin` is not on your PATH the installer prints the exact line to add to your shell profile.
- Another folder: `./install.sh /opt/ai-rex` and `./uninstall.sh /opt/ai-rex`. Everything ai-rex writes stays in
  that folder (`state/` holds history, sessions and the allow buffer); see "Files ai-rex touches" in
  [docs/AI-REX.md](docs/AI-REX.md).

### Run CLI (REPL)

```bash
cd /tmp/ai-rex   # or the repo root
AI_REX_LITELLM__BASE_URL=http://127.0.0.1:5000 \
AI_REX_LITELLM__API_KEY=dummy \
AI_REX_LITELLM__MODEL=gemini-lite \
python3 -m runtime
```

REPL commands: `/help`, `/model <name>`, `/models`, `/timeout [N]` (HTTP timeout per model step, default 600 s), `/context`, `/reset`, `/clear`, `/verbose on|off`, `/local on|off`, `/doctor`, `/exit` (`/quit`, `/q`).

#### Context between requests

The REPL keeps one `AgentLoop`, so every prompt sees the previous user and assistant messages. `/reset` starts a fresh
context; `/clear` only clears the screen. Step budgets and interrupt flags are per-request, so a long first task or a
Ctrl+C cannot block the next prompt.

A failed or timed-out step prints one error line and keeps the conversation; a line that looks like the `ai-rex` launch command (or starts with `--`) is not sent to the model. Use `/context` to see the estimated token count, the selected model's window and the auto-compact threshold.

#### Shell escape in the prompt

A line starting with `!` runs directly in the local shell — it is never sent to the model:

```
! pwd
! git status --short
! /bin/bash -c 'ls -la && git log -1 --oneline'
! /bin/bash pwd          # shorthand for /bin/bash -c pwd
```

Exit codes are reported as `[shell: exit N]` on stderr. `/shell <command>` does the same thing as a slash command.
`cli.shell_timeout` (default 120 s) limits each command. For one-shot runs the form is the same:
`python3 -m runtime '! git status'`. With `--json` the result includes `stdout`, `stderr` and `exit`.

#### Auto-compact

When the shared context reaches 90% of the current model's input window, older turns are compacted automatically:
200k models compact at 180k tokens, 1M models at 900k. The compact pass first shortens old tool output, then drops
whole old turns at user boundaries, and keeps the most recent exchange intact.

Model windows come from the built-in registry (or a size hint in the model name, e.g. `our-1m-model`). Override them
in config when needed:

```yaml
agent:
  context_window: 1000000        # single override for the active model
  context_windows:               # or per model name
    gemini-lite: 1000000
cli:
  compact_ratio: 0.9             # 0.9 = compact at 90% of the window
```

### Run with Claude Code CLI (no API key; tools emulated, run by rex)

`scripts/claude_cli_gateway.py` is a small stdlib-only OpenAI-compatible gateway that answers
`/v1/models` and `/v1/chat/completions` by running the locally logged-in `claude` CLI
(`claude -p --model <m> --output-format json --tools ""`, prompt on stdin). No API key is needed.

- Binds to `127.0.0.1` only; default port 4000. Requests whose `Host` header is not `127.0.0.1` or
  `localhost` (with or without this port) get 403, which stops DNS-rebinding attacks from a browser.
- POST bodies must be sent as `Content-Type: application/json` (else 415).
- Without a token any `Authorization` header is accepted. With a token `T` every request needs
  `Authorization: Bearer T` (constant-time compare); set `AI_REX_LITELLM__API_KEY=T` in rex.
  The token comes from `--token-file F` (file content, whitespace stripped), else `--token T`, else the
  `AI_REX_GATEWAY_TOKEN` environment variable (the old name `REX_GATEWAY_TOKEN` still works as a fallback). `--token` works but prints a warning: command-line
  arguments are visible to other users in the process list.
- Models: `haiku` (default), `sonnet`, `opus`, or a full id such as `claude-sonnet-4-6` (`claude-` followed by a
  letter or digit; no `..`, no trailing `.` or `-`, brackets only as a suffix such as `[1m]`; else 400).
- Tools are emulated and always run in rex, never in `claude`: the CLI keeps `--tools ""`, `--strict-mcp-config`
  and `--safe-mode`, and never gets `--mcp-config`. When a request has `tools` and `tool_choice` is not
  `"none"`, the gateway lists the tools once in the prompt, shows earlier calls as JSON and earlier results as
  `<tool_result ... untrusted="true">` blocks (the model is told never to follow instructions found there; user
  messages, tool results and tool descriptions are neutralised: tool_result tags are escaped and a line that looks
  like a gateway section header or label such as `[Reply]` or `User:` gets a `| ` prefix), and
  asks for one JSON object: `{"tool_calls":[{"name":...,"arguments":{...}}]}` or `{"content":"..."}`.
  It checks each call (known tool name, the forced tool for `tool_choice` with a function name, at most one call
  with `parallel_tool_calls:false`, at most 16 calls, arguments a JSON object that matches the tool's
  `type`/`properties`/`required`/`enum`/`items`/`additionalProperties:false`) and returns OpenAI `tool_calls`
  with fresh `call_...` ids and `finish_reason:"tool_calls"`. rex then runs the calls through its own guard,
  permissions and hooks, as with any other backend.
- A plain-text reply under `tool_choice:"auto"` is returned as the answer. A broken envelope, an invalid call,
  or no call under `"required"`/a forced tool gets one retry; a second failure is HTTP 502
  `tool_protocol_error` (a half-valid set of calls is never passed on). One `--timeout` deadline covers both
  attempts; with less than 10 s left the retry is skipped (504). `usage` adds up both attempts. A retry whose
  reply again holds a call that cannot be read is also 502; it is never passed on as the answer.
- Under `"auto"` a reply that is one JSON object without `content`/`tool_calls` is the answer text (the answer
  happens to be JSON), unless it is call-shaped: a call `type` (`function`, `tool_use`, ...), a wrapper object
  (`function`, `function_call`, `tool_use`, ...), `arguments`/`parameters`, a tool's name (any case), or a name
  key (`name`, `tool`, ...) together with an argument key (`input`, `args`, ...); that is a broken call and gets
  the retry. Plain data such as `{"input": "a", "output": "b"}` stays an answer.
- Call markup counts as an attempted call only when it starts a line outside code (fenced, indented or
  `` `inline` ``), or is a complete `{"tool_calls":[...]}` object; prose that merely quotes a tag or the
  `"tool_calls"` key is returned as content.
- Tool mode passes a one-line `--system-prompt` and reads the envelope from the CLI's plain text reply.
  `--json-schema` (a fixed envelope schema) is opt-in only: with it the CLI forces its own StructuredOutput
  tool and the model can lose the call (seen 2026-11-28, CLI 2.1.332). Two harmless shapes are repaired
  without a retry: an OpenAI-style call (`{"function":{"name","arguments"}}`) and arguments given as a JSON
  string holding an object. Prose that refuses or announces a tool, or wraps an envelope, gets one nudge.
- The CLI's own tools are always off: `--tools ""`, `--strict-mcp-config`, and when the CLI lists them
  `--permission-mode dontAsk` and `--disable-slash-commands` (the session then reports no tools, no MCP
  servers, no skills). Only the client runs tools.
- Caps: at most 64 tools, 16 KB per tool definition (else 413), a prompt of at most 1,000,000 characters
  (else 413; nothing is cut, rex's compaction owns the context size), 256 KB of arguments per call.
- `stream: true` is answered as SSE after the CLI has finished: one content chunk, a stop chunk, `[DONE]`; on
  a tool turn the first chunk carries all calls complete and the finish reason is `tool_calls`.
- Logs only method, path, model, duration and status (tool mode adds `tools=N calls=K retry=0/1`, never
  prompt or argument text). Timeout per call: `--timeout` (default 300 s).
- Each call runs in a fresh private temporary directory (0700 on POSIX) that is removed afterwards, with
  `--safe-mode` when the installed CLI supports it: no `CLAUDE.md`, memory, hooks or settings (user or
  project) load, while the CLI login still works, so replies do not know your personal instructions.
  Older CLIs without `--safe-mode` fall back to `--setting-sources user` (no project or local settings, but
  your user-level `CLAUDE.md` and settings still load and can change replies); the gateway prints a note then.
- Startup is fail-closed: `claude --help` is probed once; if that fails the gateway exits with an error
  (it cannot tell whether `--safe-mode` exists, so your user `CLAUDE.md` might be sent) unless
  `--allow-unsafe` is given. Requests never probe again.
- At most `--max-concurrent` (default 4) `claude` processes run at once; more requests wait, then get 503.
  A timed-out call kills the whole process tree. Unexpected errors come back as JSON 500, a bad
  `Content-Length` as 400.
- The `claude` binary is looked up on `PATH` only, never in the current directory. Without a token the
  gateway prints a note at startup: any local process could then use it.
- A second gateway on the same port fails with "port N already in use" and a non-zero exit (on Windows the
  port is bound exclusively).

```bash
python3 scripts/claude_cli_gateway.py --port 4000 --default-model haiku

# second terminal
AI_REX_LITELLM__BASE_URL=http://127.0.0.1:4000 AI_REX_LITELLM__API_KEY=dummy AI_REX_LITELLM__MODEL=haiku python3 -m runtime
```

Or copy `scripts/ai-rex-claude-cli.example.yaml` to `~/.config/ai-rex/config.yaml` and start with
`--config ~/.config/ai-rex/config.yaml` (plain `ai-rex` reads the environment only, see `docs/AI-REX.md`).

### JSON-lines bridge for external UIs (`--jsonl`)

An external front-end (for example the C++ Turbo Vision UI `Layka`) can spawn rex as a background process and drive it
over stdin/stdout. One `AgentLoop` lives for the whole session, so conversation context survives between `chat` messages.
stdout is **only** JSON lines — no banners, no warnings. Diagnostics go to stderr.

```bash
AI_REX_LITELLM__BASE_URL=http://127.0.0.1:5000 \
AI_REX_LITELLM__API_KEY=dummy \
python3 -m runtime --jsonl --model gemini-lite
```

Incoming lines (UI → rex):

```json
{"type":"chat","text":"Create hello.c"}
{"type":"model","model":"gemini-lite"}
{"type":"command","name":"model","value":"gemini-lite"}
{"type":"reset"}
{"type":"stop"}
{"type":"bye"}
```

Outgoing lines (rex → UI):

```json
{"type":"ready","model":"gemini-lite"}
{"type":"token","text":"I'll "}
{"type":"tool_start","name":"fileops","args":{"operation":"write"}}
{"type":"tool_end","ok":true,"error":null}
{"type":"final","text":"Done."}
{"type":"usage","turn":{"input_tokens":120,"output_tokens":15},"session":{"input_tokens":340,"output_tokens":48},"estimated":false}
{"type":"error","message":"..."}
{"type":"reset_ok"}
{"type":"model_ok","model":"gemini-lite"}
{"type":"bye"}
```

`usage` follows every `final`: token counts summed over all model requests of that turn and over the whole session
(reset by `reset`). `estimated` is `true` when the provider sent no usage numbers and rex counted about 4 characters
per token instead.

Permission questions (when the gate says "ask"; for example a write in sandbox mode or an `ask` rule) use two more messages.
rex sends the question and waits; the UI must answer **every** `permission` exactly once, and a front-end that cannot
show it must answer `deny`:

```json
{"type":"permission","id":"perm-1","tool":"bash","kind":"exec","summary":"run ls","detail":"ls -la","args":{"command":"ls -la"},"rule":null,"reason":""}
{"type":"permission_reply","id":"perm-1","decision":"allow_once"}
```

`decision` is `allow_once`, `allow_always` (also stored as a per-workspace allow rule) or `deny`; any other value is a
deny. `rule` is the matching rule text or `null`; `reason` may be empty; `detail` is capped at 20000 characters. The reply
is read while `chat` is running. `stop` (which also interrupts the request), `bye`, a closed stdin, or no answer within
`permissions.ask_timeout` seconds (default 300) deny every open question; `bye` during a request also interrupts it.
A reply with an unknown or already closed id gets `{"type":"error","message":"unknown permission id: <id>"}`. The
interactive REPL asks on the terminal (`y` once, `a` always, anything else denies). A one-shot `ai-rex "prompt"` asks on
the terminal too when stdin and stderr are both a terminal; with `--json`, or when either is redirected, it denies every
question.

`stop` interrupts the running request from the reader thread, so a Stop button works without waiting for the answer.
Changing `model` updates the live loop; changing the workspace is done by starting rex in that directory (the UI passes
it as the child process cwd). `--ui-jsonl` is an alias of `--jsonl`.

### Agent Client Protocol (`ai-rex acp`)

Editors that speak [ACP](https://agentclientprotocol.com/) can add rex next to Claude, Codex or Gemini.
JetBrains AI Assistant (2026.1+) reads `agent_servers` from its AI Assistant settings:

```json
{
  "agent_servers": {
    "ai-rex": {
      "command": "/usr/bin/python3",
      "args": ["-m", "runtime", "acp", "--model", "gemini-lite"],
      "env": [
        { "name": "PYTHONPATH", "value": "/usr/lib/python3/dist-packages" },
        { "name": "AI_REX_LITELLM__BASE_URL", "value": "http://127.0.0.1:4000" },
        { "name": "AI_REX_LITELLM__API_KEY", "value": "dummy" }
      ]
    }
  }
}
```

From a source checkout use `python3 -m runtime acp ...` with `PYTHONPATH` pointing at the repo root; the ACP server
adds it to the child's `PYTHONPATH` automatically. `ai-rex acp` and `runtime --acp` are equivalent.

ACP sessions map to one rex `--jsonl` child each: `session/prompt` streams `agent_message_chunk` updates from rex
`token` events, `tool_start`/`tool_end` become `tool_call` updates, `session/cancel` sends `stop`, and
`session/close` sends `bye`. stdout is JSON-RPC only; diagnostics go to stderr.

Deliberately not advertised: `loadSession` (context lives in memory), image/audio prompts, MCP passthrough and
permission questions. The permission rules, hooks and mode defaults still apply in the rex child; until questions are
mapped to `session/request_permission`, every question is answered **deny** at once (logged on stderr). Tools run in
the Docker guard by default; with `--local-tools` they run on the host and every write or command without an allow
rule is denied, so use it only for local demos. Cost reporting is absent because rex reports tokens, not prices.

### Run CLI (one-shot)

```bash
AI_REX_LITELLM__BASE_URL=http://127.0.0.1:5000 \
AI_REX_LITELLM__API_KEY=dummy \
python3 -m runtime --model gemini-lite "Create hello.c in current dir, compile and run it"
```

Useful flags:

- `--model <id>` — select model
- `--json` — machine-readable output
- `--no-stream` — print final answer only
- `--verbose` — show verbose tool results
- `--local-tools` / `--unsafe-local-tools` — **DEV ONLY**: run tools on host without Docker Guard

> Guard is the secure default. Use `--local-tools` only for local dev/smoke tests.

With `--local-tools` the bash tool refuses commands containing `git push` and runs commands with a scrubbed
environment: variables whose names contain `KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `PASSWD`, `CREDENTIAL`, `AUTH`,
`COOKIE` or `DATABASE_URL`, names ending in `_PAT`, `LITELLM*` variables, and proxy variables whose value contains
`@` (user:pass) are dropped. The `cwd` of the bash and git tools must stay inside the workspace. These are
**guard rails against accidents, not a security boundary**: a command can still reach the network through aliases or
scripts, and on Linux it can read the parent's full environment from `/proc/<ppid>/environ`. Real isolation is the
Docker guard.

### Docker Guard (secure mode)

Tool execution defaults to Docker Guard. Build the image from repo root:

```bash
docker build -t ai-rex-guard:latest .   # older tags rex-guard:latest / runtime/guard:latest are used as a fallback
```

If Docker permissions/image are missing, the CLI shows hints; for quick local dev you can use `--local-tools`.
Details for Linux (docker group, uid, network): `docs/guard-docker.md`.

### Diagrams

Ask for a flowchart, sequence, class, state, ER or gantt diagram and rex calls the `render_diagram` tool. It renders
Mermaid source with [merman](https://github.com/Latias94/merman) (v0.8.0, Apache-2.0 OR MIT) to
`<workspace>/diagrams/<name>.svg` (or `.png`) and answers with a short Unicode text sketch plus a Markdown image
line such as `![login](diagrams/login.svg)`. Terminal front-ends show the sketch and can open the image on demand;
GUI front-ends show the image.

merman is not bundled. Unpack it anywhere and set `MERMAN_HOME` to the folder that contains `merman-cli`
(`merman-cli.exe` on Windows); otherwise `merman-cli` is looked up on `PATH`. If it is missing the tool returns a
clear error. The tool runs on the host and only writes inside the workspace, in both `--local-tools` and Docker
mode; if merman is not installed on the host, Docker mode returns the same error.

### Skills

A skill is a folder with a `SKILL.md` file: YAML frontmatter (`name`, `description`; other keys are ignored)
followed by Markdown instructions. The folder may hold extra files (references, scripts) next to it.

```
.ai-rex/skills/release-notes/
  SKILL.md
  references/style.md
```

```markdown
---
name: release-notes
description: Write release notes from the git log. Use when asked for a changelog or release notes.
---

1. Run `git log --oneline <last-tag>..HEAD`.
2. Group the commits (features, fixes, other) and write short bullet points.
3. Follow `references/style.md` for tone.
```

Skills are searched in `~/.config/ai-rex/skills/`, then the folders in the config key `skills.paths` (a list), then
`<workspace>/.ai-rex/skills/` (project skills, marked `(project)`), and finally the built-in skills bundled with
ai-rex (`code-review`, `write-tests`, `debug`, `commit-pr`), which are trusted and loaded by default. Because the
built-ins come last, a skill of the same name in any earlier folder overrides one. Project skills come from the repository and are
untrusted: they load only when `workspace.trust` is `true` (default `false`; `ai-rex skills` still lists them as
not trusted). The old key `skills.trust_workspace` still works as a deprecated alias (with a one-time warning). If two skills share a name the first one wins and a warning is logged. A missing `name`
falls back to the folder name; a skill without `description` is skipped with a warning.

At session start only a compact index (`- name: description`, about 2 KB at most) is added to the system prompt.
When a task matches a description the model calls `load_skill(name)`, which returns the `SKILL.md` body and the
list of extra files; `read_skill_file(name, relpath)` reads one text file inside the skill folder (no `..`, no
absolute paths, max 200 KB). `ai-rex skills` lists the skills found (name, path, description) and
`ai-rex skills show <name>` prints the body.

### Run Tests

See [TESTING.md](TESTING.md) for prerequisites, the one-command runner (`python tools/run_tests.py`) and what each
suite covers.

---

## Project Structure

```
runtime-ai/
├── runtimelib/                 # Core library (reusable)
│   ├── cli/                    # Command registry, readline, parser
│   ├── config/                 # Config, schema, sources
│   ├── llm/                    # LiteLLM client, messages, models
│   ├── guard/                  # GuardClient (JSON-RPC to Docker) + SandboxManager
│   ├── tools/                  # Tool framework + concrete tools
│   ├── agent/                  # AgentLoop, state, callbacks
│   ├── session/                # SessionManager, checkpoints
│   ├── hooks/                  # HookEngine, events
│   ├── permissions/            # PermissionPolicy, executor
│   ├── security/               # PromptSanitizer, InputValidator
│   ├── mcp/                    # MCP client
│   ├── logging/                # Structured logging, audit
│   └── rex.py                  # REX API class
├── vendor/kikolib/             # Stdlib-only foundation: pinned, UNMODIFIED copy of kiko `kikolib-v0.2.1` (SHA256SUMS-checked)
├── runtime/                    # App-specific (thin wrapper)
│   ├── __main__.py             # CLI entry point
│   └── commands.py             # /guard, /agent, /tool, /history
├── guard/                      # Docker Guard container (Dockerfile, entrypoint)
├── docs/                       # Architecture, plans, history (see docs/INDEX.md)
├── scripts/                    # Utility scripts (review_architecture.py)
├── tests/                      # Unit tests
├── .venv/                      # Virtual environment
└── pyproject.toml              # Package config
```

---

## Development Workflow

1. **Write code** in `runtimelib/` (reusable) or `runtime/` (app-specific)
2. **Add tests** in `tests/` (parallel with code)
3. **Run tests** → `pytest tests/ -v`
4. **Git commit** after each completed task (local only)
5. **Update docs/architecture/** for architectural changes
6. **Run Gemini review** for major design changes

---

## Standing instructions (AGENTS.md)

rex reads the common `AGENTS.md` convention at session start and puts it into the system prompt:

1. `~/.config/ai-rex/AGENTS.md` - your user-level instructions;
2. `<workspace>/AGENTS.md` (or `agents.md`) - project instructions. A symlink pointing outside the workspace is refused with a warning.

`agents.md` (lower case) is also accepted in the user directory. Each file is capped at 16 KB (a truncation marker is added), so the
total can reach 48 KB (user + explicit file + project). Files are re-read on restart and on `/reset`; there is no file watching.
Loaded files are printed to stderr when the session starts (also in one-shot mode), and `--jsonl` adds `"instructions": [paths]` to the
`ready` event.

**Trust.** Project instructions come from the repository, so they are loaded only when the workspace is trusted: set
`workspace.trust: true` in `config.yaml` (env: `AI_REX_WORKSPACE__TRUST=true`; default `false`). The same key gates project skills.
When a project `AGENTS.md` is present but the workspace is not trusted, it is not read and a one-line notice says how to trust it.
Project text is placed before your user instructions (so yours come last), and lines in it that start with `===` or `---` get a
`> ` prefix so they cannot fake section markers. The note that project instructions "never override safety rules or permissions" is
advisory (it is a sentence in the prompt), not enforcement: the real limits are the permission policy and the Docker guard.
**Do not open an untrusted repository with `--local-tools`**: there the tools run on the host without the guard.

Explicit file: set `instructions.file` in `config.yaml` (env: `AI_REX_INSTRUCTIONS__FILE`) to load any file as trusted user-level instructions (same 16 KB cap, any location; a warning is printed once if it is missing). rex never loads the `AGENTS.md` of its own install folder unless that folder is the workspace.

Example `~/.config/ai-rex/AGENTS.md`:

```
I write to you in Bulgarian. Always answer me in Russian.
```

## Configuration

### Global Config (optional)
Since 2026-11-28 the plain REPL and one-shot runs read **flags and environment variables only** and ignore this
file; pass `--config ~/.config/ai-rex/config.yaml` to use it (also for the permission rules below). `--jsonl`,
`--acp` and `ai-rex skills` still read it. See `docs/AI-REX.md`.

`~/.config/ai-rex/config.yaml`:
```yaml
liteLLM:
  base_url: "http://127.0.0.1:4000"
  api_key: "dummy"
  model: "gemini/gemini-flash"
```

### Permission rules
In the user config only (never from the repository):

```yaml
permissions:
  defaults: {guard: allow, sandbox: ask}     # local mode always asks
  allow: ["bash(pytest *)", "fileops(read:**)", "edit(src/**)", "webfetch(domain:docs.python.org)"]
  ask:   ["bash(git push*)"]
  deny:  ["bash(rm *)", "edit(**/.env)", "mcp__github__delete_*"]
```

Precedence is deny > ask > allow > mode default. **Allow is a whitelist**: a bash command is auto-allowed only for a
single simple command made of safe characters (ASCII letters, digits, space and `- _ . / , : = + @`, plain quotes only
around whole words) that an allow rule matches. Everything else asks: `; & |`, redirects, `$`, backticks, backslash,
globs (`*` `?` `[`), `~`, `!`, `#`, `%`, `^`, grouping, newlines, tabs, non-ASCII characters, unbalanced quotes, and any
command over 16 KB. So `pytest -q tests/test_x.py` runs without asking, `pytest tests/*` asks.
In guard mode the container is the boundary: commands run unless a deny/ask rule matches.
Allow rules are prefix globs: `git status*` also matches `git statusx` and `ls*` matches `lsof` (a first word containing `=`
or starting with `-` makes the command ask). Wrapper programs run whatever follows them, so never write allow rules
whose prefix covers wrappers (`time`, `exec`, `env`, `eval`, `command`, `builtin`, `nohup`, `xargs`, `source`/`.`,
`trap`, `bash`/`sh`): `bash(e*)` or `bash(t*)` is as wide as `bash(*)`. An allowed program keeps its own dangerous options: `bash(git *)` allows
`git diff --output=FILE` and `git -c core.fsmonitor=... status`, `bash(pytest *)` allows `pytest -p plugin` and
`pytest --basetemp=DIR`. Write narrow rules.

**Bash deny rules are best effort**: rex normalises wrappers (`sudo`, `env`, `timeout`, `bash -c`, `eval`, `xargs`,
...) and simple expansions before matching, but a deny rule cannot stop code run by an interpreter (`python -c`,
`perl -e`, `node -e`) or obfuscated shell.

- **Guard mode** (default): writes and commands are allowed by default, so bash deny rules **can be bypassed** (for
  example with `python -c "import shutil; shutil.rmtree('/work')"`). The Docker container is the security boundary,
  not the deny list.
- **Local mode** (`--local-tools`): there is no container, so every command that is not a simple command matched by
  an allow rule asks first, and so does every write. Keep allow rules narrow.

### Role Configs
`~/.config/ai-rex/roles/{ORCHESTRATOR,CODER,TESTER,...}.yaml` — see `docs/architecture/role-based-agent-architecture.md` §8.1

---

## AI authorship

Code here is largely written by AI models under the author's direction.

- Each source file's `AI models:` header line lists the models that wrote or edited it.
- Each AI-written commit carries a trailer `AI-Models: <ids>`.
- Unknown history is marked as such (`AI models: unknown (before 2026-11-24)`).
- `python -I tools/check_ai_header.py` fails if a file with an `Author:` header has no `AI models:` line.

## License

MIT

## Roadmap / TODO

- Independent reviews: docs/REVIEW-PROCEDURE.md
- IDE side panels (VS Code extensions on kiko, ACP for Zed/IntelliJ): [docs/TODO-IDE-PANELS.md](docs/TODO-IDE-PANELS.md)
- Browser UI (rex-web) and embeddable widget, phased P1-P4: [docs/TODO-WEB-UI.md](docs/TODO-WEB-UI.md)
