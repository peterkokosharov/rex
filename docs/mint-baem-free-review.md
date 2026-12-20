# ai-runtime-rex Review (refactor/ai-runtime-rex branch)

Date: 2026-11-28  
Branch: `refactor/ai-runtime-rex` @ `f0579b4`  
Scope: `~/rex/ai_runtime_rex/` (81 Python files) + `runtime/`, `orchestrator/`, `guard/`, `native/`

## Summary

This is the refactored version of rex — a significant restructure from the original `runtimelib/` layout. The refactor introduces `ai_runtime_rex/` as the new package, with `ai_runtime_rex.core/` as the engine and `ai_runtime_rex.runtime/` for runtime/embed concerns. A back-compat shim (`runtimelib/`) aliases to `ai_runtime_rex.core`.

**Verdict: The refactor is a genuine improvement in structure, but it introduced new problems (duplicated code, larger files, more complexity). The project is still trying to do too much. The sandbox/terminal-safety work is the strongest part.**

## Structure

### New layout
- `ai_runtime_rex/` — main package (81 Python files)
- `ai_runtime_rex/core/` — engine (agent, tools, llm, config, guard, hooks, permissions, security, session, skills, acp, mcp, native, profiles, trust)
- `ai_runtime_rex/runtime/` — runtime/embed (embed, envconfig, providers, rexconfig, shellsetup)
- `ai_runtime_rex/api.py` — Agent facade for in-process use
- `runtimelib/` — back-compat shim → ai_runtime_rex.core
- `runtime/` — CLI entry point
- `orchestrator/` — sub-agent spawning
- `guard/` — Docker guard entrypoint
- `native/` — C++ extension with Python fallback
- `scripts/`, `tools/`, `packaging/`, `tests/`, `docs/`

### Positives
- `ai_runtime_rex/` is a real package — importable, has `__init__.py`, version, exports.
- `api.py` is excellent — clean `Agent` facade for in-process use (an ERP application, scripts). `run()`, `stream()`, `reset()`, `close()` with context manager. Right abstraction for ERP integration.
- `core/` subpackage is well-organized with clear submodules.
- `runtime/` subpackage separates runtime concerns from the engine.
- Back-compat shim (`runtimelib/`) is a pragmatic migration strategy.
- `rex.config` (INI format) is more user-friendly than YAML. Has backends, tools, permissions.
- Install/uninstall scripts — proper packaging for Linux/macOS/FreeBSD.
- `native/` with Python fallback — graceful degradation.

### Concerns
- Three packages for one product: `ai_runtime_rex/`, `runtime/`, `orchestrator/`. Still confusing.
- `runtimelib/` shim adds import complexity. Meta-path finder is clever but fragile.
- `rex_runtime_lib/` — another package? Appears to be a duplicate or facade.
- `native/` — unclear purpose. Is it a C++ Turbo Vision UI? Should be documented or removed.
- `__pycache__` everywhere — should be in `.gitignore`.
- `ai-rex` wrapper script tracked in git but not executable (chmod issue).

## Code Quality

### Strengths
- `api.py` — clean, well-documented facade.
- `edit.py` — excellent. Exact match, hash check, unified diff, CRLF handling. Now with `plan_edit`/`apply_edit` separation.
- `bash.py` — improved significantly. `find_bash()` handles Windows Git Bash, `scrubbed_env()` removes secrets, `blocks_git_push()` prevents accidental pushes, process tree killing on timeout.
- `tty.py` — new module for terminal safety (termios restore). Strongest recent addition.
- `context.py` — sophisticated token estimation, compaction, threshold calculation.
- `sandbox.py` — guard client abstraction with local fallback.
- `paths.py` — clean path/config management with legacy migration.
- `allow_buffer.py` — persistent allow buffer for permissions. Good UX.

### Weaknesses
- Files got BIGGER, not smaller: `loop.py` 777→1107 lines, `rules.py` 1261→1358. Refactor added code.
- `_execute_tool_calls` is ~150 lines of deeply nested try/except. Hard to follow.
- Inline imports everywhere (`from .fileops import resolve_in_workspace` inside methods). Circular import smell.
- `_instructions` is still a class attribute — mutable class-level state. Test pollution risk.
- `READ_TRACKER = ReadTracker()` global — fragile for tests and sub-agents.
- Deprecated `runtimelib` shim — adds indirection.
- `ai_runtime_rex/core/__init__.py` is 100+ lines of imports. God-module.
- `__pycache__` in git — should be in `.gitignore`.

### Style
- Consistent SPDX headers — good.
- `# LLM: ...` comments everywhere — interesting provenance, but adds noise.
- Ruff config (line-length 100, py312) is reasonable.
- mypy with `disallow_untyped_defs = false` — too permissive.

## Architecture

### Strengths
- `Agent` facade (`api.py`) — clean in-process API. Right abstraction for ERP integration.
- `rex.config` (INI) — much more user-friendly than YAML. Has backends, tools, permissions.
- Terminal safety — `tty.py`, termios restore, broken pipe handling. Real problem solved well.
- Permission allow buffer — persistent "allow always" for long runs.
- Profile system — instruction layers (programming/java, programming/python).
- Skills — built-in skills with discovery. Well-organized.
- MCP integration — real MCP client with stdio transport.
- ACP server — editor integration. Forward-looking.

### Concerns
- "Everything in one process" — still the case.
- No clear plugin boundary — tools still hardcoded in `_init_default_tools`.
- Config persistence — `save()` still raises NotImplementedError (but `rex.config` is INI and editable).
- Global config singleton — still there.
- Orchestrator is still partially wired — git log shows "unwired" features.
- `native/` directory — still unclear purpose.

## Testing

### Strengths
- 780 passed, 1 failed (chmod issue). Excellent pass rate.
- 48 test files — comprehensive coverage.
- `test_terminal_safety.py` — 37 tests for terminal safety. Strongest test file.
- `test_launcher_pythonpath.py` — tests the launcher script.
- Fakes and fixtures — proper test isolation.

### Concerns
- Tests still require `PYTHONPATH=vendor:.` — not installable as a package.
- No pytest installed — relies on uv cache. Real gap for new developers.
- `pytest.mark.asyncio` warnings — pytest-asyncio not configured.
- 401 warnings — mostly deprecation warnings from `__package__ != __spec__.parent`.
- Test speed: 145 seconds for full suite.
- `test_launcher_pythonpath.py` failure — `ai-rex` file not executable. Packaging bug.

## Security

### Strengths
- Docker guard as security boundary. Read-only rootfs, resource limits, cap_drop.
- Env scrubbing — secrets never passed to commands.
- Git push blocking — guard rail (acknowledged as not a security boundary).
- Read-before-edit — hash check prevents stale edits.
- Path traversal prevention — workspace-relative paths.
- Input validation — control chars, zero-width, unicode norm.
- Prompt injection protection — zone separation.
- Allow buffer — persistent permission decisions without compromising security.

### Concerns
- `--unsafe-local-tools` — still the dev path. Name is long and easy to forget.
- Guard image name mismatch — config defaults to `ai-rex-guard:latest` but image was built as `runtime/guard:latest`.
- `blocks_git_push` regex — still trivially bypassable.
- Secret scrubbing — relies on name patterns. A secret named `MY_CONFIG` would pass through.
- No rate limiting on tool execution.

## Documentation

### Strengths
- README is comprehensive (install, run, config, ACP, JSONL bridge, Claude CLI gateway).
- MINT.md — excellent test runbook. Clear, step-by-step, with expectations and stop rules.
- docs/INDEX.md — reading order.
- CONNECTING-MODELS.md — clear model setup.
- TODO task files — good project management.

### Concerns
- README is very long (500+ lines). Hard to navigate.
- Docs reference paths that may not exist.
- Stale references — "unwired" features still documented as done.
- No API reference for the Python API.

## Packaging

### Strengths
- `install.sh` / `uninstall.sh` — proper install/uninstall for Linux/macOS/FreeBSD.
- `packaging/` — deb/win packaging scripts.
- `rex.config` (INI) — user-friendly config format.
- `pyproject.toml` — proper metadata.

### Concerns
- No pip install works out of the box (no venv, no pip installed).
- `vendor/kikolib/` — still a full copy of an external library. Bloats the repo.
- `packaging/vendor/` — another vendor directory. Duplicated vendoring.
- `ai-rex` wrapper not executable — packaging bug.
- `__pycache__` in git — should be in `.gitignore`.

## Key Improvements Over Original (runtimelib version)

1. `api.py` — clean `Agent` facade for in-process use. Biggest improvement. ERP integration is now first-class.
2. `rex.config` (INI) — much more user-friendly than YAML.
3. Terminal safety — `tty.py`, termios restore, broken pipe handling. Real problem solved well.
4. Allow buffer — persistent permission decisions. Good UX.
5. Profile system — instruction layers for context-specific prompts.
6. Skills — built-in skills with discovery. Well-organized.
7. MINT.md — excellent test runbook.
8. Install/uninstall scripts — proper packaging.
9. Context compaction — more sophisticated.

## Overall Assessment

### What's genuinely good
1. Stdlib-only constraint is real and well-executed.
2. Security model is thoughtful (guard, permissions, scrubbing, allow buffer).
3. Edit tool is excellent.
4. Terminal safety is the strongest new feature.
5. `api.py` is the right abstraction for in-process use.
6. Test suite is large and mostly passing (780/781).
7. MINT.md is an excellent test runbook.

### What needs work
1. File sizes: split `loop.py`, `rules.py`, `__main__.py`.
2. Package structure: consolidate `runtime/`, `ai_runtime_rex/`, `orchestrator/`.
3. Vendored deps: replace `vendor/kikolib/` with git submodule or published package.
4. Test setup: make `pip install -e .` work. Document dev setup.
5. Config persistence: allow saving config changes from CLI.
6. Dead code: remove unwired features or wire them properly.
7. mypy: enable `disallow_untyped_defs` gradually.
8. Async tests: fix pytest-asyncio configuration.
9. `__pycache__` in git: add to `.gitignore`.
10. `ai-rex` wrapper permissions: make executable in git.

### Bottom line
The refactor is a genuine improvement — better structure, better UX, better terminal safety, better packaging. But it's still trying to do everything (CLI, ACP, JSONL, MCP, orchestrator, skills, websearch, diagram rendering, native C++ extension) and the seams are showing. The strongest parts are the sandbox/terminal-safety work and the `api.py` facade. The weakest are the monolithic files and the vendored dependencies.

**Recommendation: This is production-ready for the CLI use case. The ACP and orchestrator features need more work. Freeze feature work, fix the packaging issues, then resume.**