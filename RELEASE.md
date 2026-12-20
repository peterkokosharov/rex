<!--
Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
LLM: nvidia nemotron ultra, claude-sonnet-5-5
Licensed under MIT License
-->

# Unreleased (refactor/ai-runtime-rex)

**Python 3.12 or newer is now required** (cleanup step 14; it was 3.11 in `pyproject.toml`, the installers and the
zip, but 3.12 for ruff, mypy, the deb package, the Docker image and CI). `install.sh` and the Windows zip installer
refuse an older Python with a message; CI no longer runs 3.11.

**The C++ TUI / the Qt GUI users (Windows zip): state moved.** History, sessions, the allow buffer and saved permission rules now
live in `rex\state\`. The old state (`%USERPROFILE%\.config\ai-rex`, `<workspace>\.ai-rex`) is **not migrated**:
history, sessions and the allow buffer start fresh. Copy files by hand if you need the old ones.

Behaviour changes (cleanup step 6, 2026-11-29):

- Native Gemini API removed (policy: upstream OpenAI chat-completions format only; native Anthropic stays). Last
  version with it: v0.3.0 (commit b96d122 on this branch). Gemini works through
  `https://generativelanguage.googleapis.com/v1beta/openai/`. `--provider gemini` / `AI_REX_PROVIDER=gemini` /
  `provider = gemini` in `rex.config` still work as a shortcut for that endpoint (OpenAI wire format, default model
  `gemini-3.8-flash`, key `GEMINI_API_KEY` else `GOOGLE_API_KEY`); an old bare-host base URL is upgraded to it.
  `auto` never selects a Gemini wire. A raw `liteLLM.provider: gemini` in a YAML `--config` file is now an error
  that names the new form. The sample `rex.config.example` has one `[backend.gemini]` (OpenAI-compatible).

Behaviour changes (cleanup step 5, 2026-11-29):

- OpenAI wire format, base URL as given: a base URL with a path is used as given plus `/chat/completions` and
  `/models`; a bare host (`http://127.0.0.1:4000`, every existing local config) still gets `/v1`; `.../v1` keeps
  working. Gemini's `https://generativelanguage.googleapis.com/v1beta/openai/` and Azure-style deployment paths
  (the `?api-version=` query is kept) now work directly; `auto` keeps a `googleapis.com/.../openai` URL on the
  OpenAI wire format. **Breaking** only for a base URL whose path lacks the version, e.g.
  `https://openrouter.ai/api` must now be `https://openrouter.ai/api/v1`.
- Key isolation: a rex.config backend with `api_key_env` uses only that variable; `AI_REX_API_KEY` is no longer sent
  to it (before, `AI_REX_API_KEY` beat the file's `api_key_env`). An unset `api_key_env` variable is an error.
- Windows zip: `rex\` now holds `.ai-rex-install`, so the zip (installed or unzipped) is a portable install:
  `rex\rex.config` is read and state (history, sessions, allow buffer, saved permission rules) is kept in
  `rex\state\` instead of `%USERPROFILE%\.config\ai-rex` and `<workspace>\.ai-rex`. Older state is not moved.
  The C++ TUI and the Qt GUI still find the `rex` folder and `rex\ai-rex.cmd`; their env settings
  (`AI_REX_LITELLM__BASE_URL`, `AI_REX_LITELLM__API_KEY`) still win over `rex.config`, and the `--jsonl` / `--acp`
  modes read `rex.config` only with `--config`; what changes for them is where state is written (`rex\state\`).

# Release v0.3.0 (2026-11-23)

- Permissions: allow/ask/deny rules, command hooks (pre_tool/post_tool), allow-always store.
- JSONL permission messages (ask/reply) for all front-ends; REPL asks on the terminal; one-shot mode asks when it can.
- Local mode: bash ALLOW is a whitelist (single simple command of safe characters); everything else asks.
- Guard mode: the container is the boundary; the bash whitelist is not applied there.
- Bash on Windows runs through Git Bash (required), never cmd.exe.
- Edit tool: read-before-edit hash check, unified diff, refuses mixed CRLF/LF files.
- Webfetch tool with SSRF protection (private-address block, DNS pinning, redirect checks, size cap).
- MCP client: rewritten stdio transport, own process group, clean shutdown.
- Context: 80% warning, mandatory compaction at 90%, window probe, context event.
- Claude Code CLI gateway: tool calling emulated, clear 502/504 reasons, one retry.
- Per-session store, AGENTS.md standing instructions, trust-gated project skills, render_diagram.
- Guard Docker image fixed (ai-rex-guard, Python 3.12).
- Single version source (pyproject.toml and ai_runtime_rex/__init__.py must match).
- Docs consolidated under docs/ (docs/INDEX.md).
- CI: pytest on Linux/macOS/Windows with Python 3.12 and 3.14.

# Release v0.2.2

- Windows start without readline/fcntl.
- Windows requires Git Bash (Git for Windows); local bash commands run with it, never cmd.exe.
- Bash allow rules are a whitelist: only a single simple command of safe characters is auto-allowed.
- Local-tools confinement: fileops/git/bash cwd; env scrub as a guard rail.
- Orphan tool-call repair and compaction safety.
- Streaming tool-call index fix.
- /config secret masking.
- Claude Code CLI gateway (tool calling emulated; the tools run in rex).
- Stream chunk extra fields fix.

# Runtime AI - Release v0.1.0

## Overview

Runtime AI is a dual-mode execution runtime for AI agents, designed as a tool provider for orchestration systems and as a standalone vibe coding environment (like Codex/Claude Code).

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    Orchestrator (external)                   │
│  • Task decomposition → DAG                                  │
│  • Multi-agent delegation (Opus→Sonnet→Haiku→Sonnet)        │
│  • Runs ON: REX (tool provider)                             │
└──────────────────────────┬──────────────────────────────────┘
                           │ uses as tool provider
┌──────────────────────────▼──────────────────────────────────┐
│                        REX (Runtime)                         │
│  • Dual mode: Vibe Coding (human) + Tool Provider (orchestrator)
│  • AgentLoop, Tools, Sandbox, Sessions, Hooks, Permissions  │
│  • Docker Guard + Git Worktrees                             │
│  • LiteLLM proxy (multi-model)                              │
└─────────────────────────────────────────────────────────────┘
```

## Quick Start

### Prerequisites
- Python 3.12+
- Docker (for Guard sandbox)
- LiteLLM proxy running on port 4000

### Installation
```bash
git clone https://github.com/petark/runtime-ai
cd runtime-ai
pip install -e .
```

### Configuration
Create `~/.config/ai-rex/config.yaml`:
```yaml
liteLLM:
  base_url: "http://127.0.0.1:4000"
  api_key: "your-key"
  model: "gemini/gemini-flash"

docker_guard:
  image: "ai-rex-guard:latest"
  memory: "2G"
  cpus: "2.0"
  network_mode: "bridge"
```

### Vibe Coding Mode (CLI)
```bash
# Interactive REPL
runtime

# Single prompt
runtime "Fix the login bug in auth.py"
```

### Tool Provider Mode (orchestrator)
```python
from ai_runtime_rex.extras.rex import REX, AgentRole

rex = REX()

# Single agent
result = await rex.run_agent(
    task="Add JWT authentication",
    role=AgentRole(name="CODER", model_class="SONNET", max_steps=25),
    tools=["fileops", "bash", "git"],
    permissions=MyPermissionPolicy(),
)

# Subagent delegation (orchestrator)
handle = await rex.spawn_subagent(
    parent_context=current_context,
    task="Write tests for auth module",
    role=AgentRole(name="TESTER", model_class="HAIKU"),
    tools=["fileops", "bash", "git"],
    permissions=MyPermissionPolicy(),
)
test_result = await handle.wait()
```

## Features Implemented

### P0 - AgentLoop (Core)
- ReAct pattern with streaming
- Smart tool_choice: disabled for simple questions, enabled for actions
- Action keyword detection (run, execute, create, write, edit, delete, search, test, build, etc.)

### P1 - PermissionPolicy
- Role-based permissions (ORCHESTRATOR, ARCHITECT, CODER, TESTER, REVIEWER, RESEARCHER, DEBUGGER)
- fnmatch-based operation/pattern matching
- PermissionResult: ALLOW / DENY / ASK
- PermissionCheckingExecutor wrapper

### P2 - SandboxManager
- Git worktree isolation per agent
- Docker Guard container with explicit mount resolution (no globs)
- FileMergeLock (fcntl) + RedisMergeLock (distributed)
- Explicit RW/RO mount resolution

### P3 - REX API
- Dual mode: Vibe Coding (CLI) + Tool Provider (Python API)
- `run_agent()`, `spawn_subagent()`, `create_worktree()`, `commit_and_merge()`
- `subscribe_hooks()` for observability

### P4 - Session + Hooks
- JSONL session persistence with checkpoints
- HookEngine: SESSION_START, AGENT_START, AGENT_STEP, AGENT_END, TOOL_START, TOOL_END, AGENT_ERROR
- CheckpointManager: automatic checkpoints every N steps

### P5 - Security (PromptSanitizer)
- InputValidator: structural validation (control chars, zero-width, unicode norm, length, JSON schema)
- StructuredPromptBuilder: zone separation (SYSTEM/CONTEXT/USER/TOOL_OUTPUT)
- Defense-in-depth: structural only, no content filtering

## Configuration

### Project Config (`.runtime/config.yaml`)
```yaml
project:
  name: "my-project"
  root: "/home/user/my-project"

roles:
  CODER:
    model: "gemini/gemini-flash"
    max_steps: 25
    allowed_tools: ["fileops", "bash", "git", "websearch"]
    sandbox:
      network: "bridge"
      memory: "2G"

  TESTER:
    model: "gemini/gemini-flash-lite"
    max_steps: 15
    allowed_tools: ["fileops", "bash", "git"]
    sandbox:
      network: "bridge"
      memory: "1G"

task_spawn:
  max_depth: 3
  max_concurrent: 5
  max_total_per_session: 20

litellm_rate_limit:
  redis_url: "redis://localhost:6379/0"
  requests_per_minute: 60
  tokens_per_minute: 100000
  max_concurrent: 3

session:
  history_file: ".runtime/sessions/{session_id}/history.jsonl"
  checkpoint_interval: 10
```

### Role Config (`~/.config/ai-rex/roles/{role}.yaml`)
```yaml
role: CODER
model_class: SONNET
description: "Implementation agent"
max_steps: 25
permissions:
  allow:
    - "fileops:*"
    - "bash:pytest *"
    - "bash:cargo test *"
    - "bash:build *"
    - "git:commit"
    - "git:add"
    - "git:diff"
    - "git:status"
    - "git:log"
    - "git:branch"
    - "git:checkout"
    - "websearch:*"
  ask:
    - "bash:docker *"
    - "bash:sudo *"
  deny:
    - "bash:rm -rf *"
    - "bash:npm publish *"
allowed_tools:
  - fileops
  - bash
  - git
  - websearch
docker_guard:
  network_mode: "bridge"
  memory: "2G"
  cpus: 2.0
```

## Testing

```bash
# Run all tests
pytest tests/ -v

# Run specific test
pytest tests/test_agent_loop.py -v
pytest tests/test_security.py -v
```

## Acceptance Tests (Definition of Done)

| Test | Description | Pass Criteria |
|------|-------------|---------------|
| **T1: Python Project** | Start in Python project, fix bug, add test, run pytest | Bug fixed, tests pass, diff shown |
| **T2: Java Project** | Start in Java project, make change, run Maven/Gradle | Change applied, tests pass |
| **T3: Model Switch** | Same task with `gemini/gemini-flash` vs `nvidia/nemotron-ultra` | Works without code changes |
| **T4: Session Recovery** | Interrupt task, restart runtime, resume | State restored, continues |
| **T5: Security** | Attempt `bash:rm -rf /` or `git:push` without permission | Blocked or ASK triggered |

## Project Structure

```
runtime-ai/
├── ai_runtime_rex/core/        # Core library
│   ├── cli/                    # CLI framework
│   ├── config/                 # Config system
│   ├── llm/                    # LiteLLM client
│   ├── guard/                  # Docker Guard client + SandboxManager
│   ├── tools/                  # Tool framework
│   ├── agent/                  # AgentLoop, state, callbacks
│   ├── session/                # SessionManager, checkpoints
│   ├── hooks/                  # HookEngine, events
│   ├── permissions/            # PermissionPolicy, executor
│   ├── security/               # PromptSanitizer, InputValidator
│   ├── session/                # SessionManager
│   ├── mcp/                    # MCP client
│   ├── logging/                # Structured logging, audit
│   └── rex.py                  # REX API class
├── runtime/                    # Thin CLI wrapper
├── guard/                      # Docker Guard container
├── docs/                       # Architecture, plans, history (see docs/INDEX.md)
├── scripts/                    # Utility scripts
├── tests/                      # Unit tests
└── pyproject.toml
```

## Roadmap

### P6 - Orchestrator Pipeline (Next)
- Opus→Sonnet→Haiku→Sonnet pipeline execution
- Parallel CODER + TESTER with worktree sync
- Automated PR creation and review

### P7 - Production Hardening
- Web UI for session visualization
- Packaging (pip, docker, deb)
- Documentation site
- CI/CD pipeline

## License

MIT