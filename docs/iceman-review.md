<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: openai/gpt-5.4
Licensed under MIT License
-->

# Iceman review: rex (rt / cli / core)

Date: 2026-12-07  
Scope: targeted full-repo review (not line-by-line every file).  
Method: scanned for risky patterns (`subprocess/shell/eval/exec/pickle/yaml.load`), read key code paths, and ran a real pytest pass.

## What was checked

- `ai_runtime_rex/rt/*` (bare `rex rt`)
- `ai_runtime_rex/cli/launch.py` (`rex` command routing)
- `runtime/__main__.py` (ai-rex runtime entry)
- `ai_runtime_rex/api.py`, `ai_runtime_rex/runtime/embed.py` (Agent/Session API)
- `ai_runtime_rex/core/agent/gate.py` (permissions)
- `ai_runtime_rex/core/hooks/commands.py` (command hooks)
- `ai_runtime_rex/core/tools/{bash,webfetch,fileops}.py`
- `ai_runtime_rex/core/trust.py`
- `tools/run_tests.py` + pytest result/JUnit evidence

Pattern scan result: no `eval/exec/shell=True/pickle/yaml.load` found in real code paths (only mentions in docs/skills).

## Smoke

- Bare `rex rt` starts and exits cleanly on EOF:
  - prints banner `▟▛ rex 0.4.0 · sonnet via kiko`
  - prints local-tools warning line
  - shows `rex>` prompt
- `rex rt --help` works (routes to ai-rex/runtime args path).

## Architecture / product assessment

### Good

- Clear separation: `core/agent`, `core/tools`, `core/permissions`, `core/hooks`, `core/mcp`, `runtime/embed`, `api`, `rt`, `runtime`.
- `rex rt` is a small working "vibe/runtime" prompt (good early CLI).
- `Agent/Session` already provide a useful embedding/streaming contract (`token/tool_start/tool_end/permission/permission_done/context/notice/final/error`).

### Product direction (matches owner clarification)

- `rex rt` = interactive vibe/runtime loop (terminal / IDE terminal): write, wait, continue.
- `rex cli` = serious host mode for orchestration/dispatcher (multi-process workflows, stable headless/JSON contract, hooks/MCP/permissions).
- Therefore CLI priority should be host contract + headless control first; TUI second on the same host.

## Findings (problems / bugs / risks)

### 1) UX/contract confusion: `rex rt` means two things
- Bare `rex rt` launches `ai_runtime_rex.rt` (rexlib prompt).
- `rex rt ARGS` passes through to `python -m runtime` (ai-rex).
- This is functional but confusing. Docs/help/doctor should state it explicitly.

### 2) Config fragmentation (3 systems)
- `gateway.toml` (bare rt)
- `config.yaml` / `AI_REX_*` / flags (ai-rex runtime)
- planned `rex.config` / `hooks.json` / `mcp.json` (rex cli host)
Risk: user confusion and inconsistent behavior. Needs a clear "who reads what" table and source-aware `--show-config`.

### 3) Webfetch redirect permission gap (security/policy)
- `webfetch` enforces scheme/IP/size/timeout/content-type checks and DNS pinning (good).
- Redirects call `redirect_check` only if it is set (`webfetch.redirect_check`).
- `rt` sets it (`gate.check_redirect`) but other contexts may not.
Risk: cross-host redirects can be followed without a permission question (while still passing IP/scheme checks). This should be made systematic (plan C08 direction is right).

### 4) Trust model too coarse (known, important)
- `trust_workspace()` is a single global `workspace.trust` (deprecated alias `skills.trust_workspace`).
Risk: project hooks/MCP/skills trust cannot be expressed safely per project/path. Matches plan C06.

### 5) Agent/Session API gaps for orchestration
- Missing `workspace=`, `session_id=`, note/add_note API (plan C07).
- `Agent.close()` only closes MCP when `tools="all"` (by design now, but limiting).
Risk: harder to build clean dispatcher/orchestration flows.

### 6) Threading/session coupling is delicate
- `Session` routes permission events via thread-local current turn; shared gate across sessions is explicitly fragile.
Recommendation: keep "1 gate = 1 session" rule explicit in docs/tests.

### 7) Base test suite is not green on this machine (blocker for strict K2)
Pytest run (real): **4557 passed, 23 failed, 14 errors, 57 skipped, 4 deselected**.

Failures/errors were concentrated in:
- `tests/test_install_ai_rex.py`
- `tests/test_install_posix.py`
- `tests/test_install_rex.py`
- `tests/test_installers_ship_toolkit.py`
- `tests/test_launcher_pythonpath.py`
- `tests/test_lib_rex_dist.py`
- `tests/test_main_cli_characterisation.py` (1 arg-error case)

This looks environment/packaging-sensitive, but it still blocks "no base-gate RED" for K2 done-when.

## Security positives (worth keeping)

- Gate is deny-first; hook/asker failures fail closed.
- No shell execution in command hooks (`shell=False`, argv list), PATH resolved via `safe_which`, timeout + process-tree kill, JSON parse errors handled.
- Bash tool is gated and has shell selection / timeout / secret-env scrubbing; bash "always ask" policy is enforced.
- Webfetch has solid SSRF basics: http/https only, DNS resolve once, private/local range blocking (incl. mapped/NAT64 case), pinned IP connect, TLS hostname verification, no env proxies, caps/limits.

## Suggestions / next steps

1. **Finish K1b/K2 properly (gate hygiene first)**
   - Make base gate reliable and explicitly scoped (whole suite vs selected suites) with JUnit counts.
   - Fix/triage the 37 install/launcher/dist failures on a clean baseline (or document/segment by environment) before claiming K2 green.
2. **Prioritize rex cli host contract for orchestration**
   - C07 (workspace/session_id/note)
   - C05/C06 (config + trust/union)
   - C08 (hooks on tool/webfetch/MCP path, redirect policy)
   - C11 (headless JSON/exit codes)
   - then TUI on top
3. **Make config/source behavior explicit**
   - `--show-config` shows source per value and active mode.
   - document rt vs ai-rex vs rex cli config model.
4. **Harden redirect policy**
   - default deny/ask for cross-host redirect when no redirect checker is present; require explicit checker in host mode.
5. **Add focused tests**
   - fileops workspace/path boundary
   - webfetch redirect/header/cross-host behavior
   - hook failure semantics and audit
   - config precedence and trust decisions
   - multi-session isolation (dispatcher/orchestration use case)

## Bottom line

- **Idea:** good and realistic.
- **`rex rt`:** works as vibe/runtime CLI.
- **`rex cli`:** right next step, but should be built as a serious host (orchestration-first), not just a prettier prompt.
- **Current status:** bootstrap/progress exists, but strict K2 is not green yet due base-gate failures on this environment.
