# Code Review — ai-rex (flint)

**Reviewer:** flint (flint-40b-free), tool: opencode
**Branch:** refactor/ai-runtime-rex
**Date:** 2026-11-28
**Commit:** e420dce
**OS:** Linux 6 (Ubuntu 24.04.1 x86_64), Python 3.12.3
**Scope:** `ai_runtime_rex/` (94 Python files), `runtime/`, `orchestrator/`, `guard/`, `native/`, `scripts/`, `tools/`, `packaging/`, `tests/`, `docs/`, `vendor/kikolib/`

## Executive summary

The `refactor/ai-runtime-rex` branch is a genuine structural improvement over the original `runtimelib/` layout: the
engine now lives in a real importable package (`ai_runtime_rex/` + `core/`), runtime/embed concerns are split out, and
the in-process facade (`api.py`) is clean. The stdlib-only claim holds, the Docker Guard boundary is real, and the
terminal-safety and permission layers are the strongest parts of the codebase.

However, the refactor did not reduce complexity — several files became giants (`loop.py` 1107, `rules.py` 1358,
`runtime/__main__.py` 1232, `scripts/claude_cli_gateway.py` 1672 lines). The documentation is partially stale and
references files that do not exist. Verdict: solid foundation, production-ready for the CLI use case, but with real
debt in monoliths, docs consistency and packaging polish.

## Structure

- Positives: `ai_runtime_rex/` is a real package (with `__init__.py`, version, exports); `api.py` is an excellent
  in-process facade; `core/` subpackages are reasonably organized; `runtime/` separates CLI from engine; back-compat
  shim `runtimelib/` aliases to the core.
- Concerns: still three package seams for one product (`ai_runtime_rex/`, `runtime/`, `orchestrator/`); shim adds
  indirection; `native/` purpose unclear.

## Code quality

- Strengths: `edit.py` (exact match, hash check, unified diff, plan/apply separation), `bash.py` (find_bash,
  scrubbed_env, git push block, process-tree kill), `tty.py` (termios restore, broken pipe), `context.py`
  (token estimation, compaction).
- Weaknesses: `agent/loop.py` is 1107 lines with deeply nested `_execute_tool_calls`; inline imports scattered;
  mutable class-level state (`_instructions`); global `READ_TRACKER`.

## Architecture

- Strengths: security model (guard, permissions, scrubbing, allow buffer), profiles, skills, MCP, ACP, facade.
- Concerns: everything still in one process; no clear plugin boundary; global config singleton; orchestrator wiring
  partial.

## Testing

Command used: `PYTHONPATH=vendor:. .venv/bin/python -m pytest -q`
Result: **1530 passed, 52 skipped, 4 deselected, 259 subtests passed, 1041 warnings, 177.33s, exit=0** (no failures).

## Security

- Strengths: Docker guard (network_mode `none`, allowed_domains, cgroups), read-before-edit, env scrubbing, git
  push block, input validation, prompt-injection zones, allow buffer.
- Concerns: `--unsafe-local-tools` still the dev path; push-block regex trivially bypassable; no rate limiting.

## Documentation

- Strengths: README comprehensive, MINT.md runbook, docs/INDEX.md.
- Concerns: 10 referenced docs files do not exist (`docs/INSTALL.md`, `docs/MODELS.md`, `docs/API-CONTRACT.md`,
  `docs/CLAUDE-CHAIN-WINDOWS.md`, `docs/FULL-PORT-PLAN.md`, `docs/IDE-ACP.md`, `docs/IDE-VSCODE.md`,
  `docs/PY_TVISION_DESIGN.md`, `docs/design/2026-11-28-kiko-models-keys-ping-exchange.md`, `docs/mint-test-report.md`);
  stale claims in review docs (test counts, chmod, branch refs).

## Docs vs code

| # | Claim | Evidence | Status |
|---|-------|----------|--------|
| 1 | Runtime is stdlib-only | pyproject.toml: dependencies = [] | ok |
| 2 | Requires Python >= 3.11 | pyproject.toml: requires-python = ">=3.11" | ok |
| 3 | Docker Guard JSON-RPC over stdio, network disabled by default | ai_runtime_rex/core/guard/__init__.py:27-37,109-124; docker-compose.yml:11 | ok |
| 4 | Session persistence JSONL + checkpoints wired into AgentLoop | ai_runtime_rex/core/agent/state.py; core/agent/loop.py | ok |
| 5 | Permissions: roles, fnmatch, ALLOW/DENY/ASK | ai_runtime_rex/core/permissions/* | ok |
| 6 | MCP client, stdio transport | ai_runtime_rex/core/mcp/__init__.py | ok |
| 7 | `ai-rex` entry via runtime.__main__:main | pyproject.toml: [project.scripts] | ok |
| 8 | rex.config INI format, backends/tools/permissions | rex.config; runtime/rexconfig.py | ok |
| 9 | Install/uninstall scripts present | install.sh, uninstall.sh, packaging/ | ok |
| 10 | Terminal safety (termios, broken pipe) | ai_runtime_rex/core/cli/tty.py; core/tools/bash.py | ok |
| 11 | Read-before-edit hash check | ai_runtime_rex/core/tools/edit.py | ok |
| 12 | Full test suite green | /tmp/review-tests.log: 1530 passed, exit=0 | ok |
| 13 | Guard image default `ai-rex-guard:latest` | ai_runtime_rex/core/guard/__init__.py:31; core/config/schema.py:115 | ok |
| 14 | ACP mode via `runtime --acp` / `ai-rex acp` | runtime/__main__.py:82,145; core/acp | ok |
| 15 | JSONL bridge via `--jsonl` / `--ui-jsonl` | runtime/__main__.py:81,251; core/cli/jsonl_bridge | ok |
| 16 | Docs reference files that do not exist | grep docs references → missing list | false |
| 17 | Review docs contain stale test/chmod/branch facts | earlier review docs vs current tree | stale |

## Packaging

- Strengths: install.sh/uninstall.sh, packaging/ (deb/win), pyproject metadata, rex.config.
- Concerns: no pip-installable out of the box story without venv; vendor duplication (`vendor/kikolib` + `packaging/vendor`).

## Suggested improvements

1. Split monoliths: `agent/loop.py` (1107), `permissions/rules.py` (1358), `runtime/__main__.py` (1232), `scripts/claude_cli_gateway.py` (1672).
2. Consolidate package seams (`ai_runtime_rex/` + `runtime/` + `orchestrator/`).
3. Create missing docs referenced by README/design (INSTALL, MODELS, API-CONTRACT, ...).
4. Refresh stale doc/review claims.
5. Fix `__package__ != __spec__.parent` deprecation warnings (1041) — packaging/import hygiene.
6. Enable mypy `disallow_untyped_defs` gradually; configure pytest-asyncio.
7. Remove inline imports and global mutable state.

## What I could not verify

- Live model runs (no keys/network in this environment); guard container runtime behaviour; native C++ compile
  (no compiler here); orchestrator end-to-end wiring.

## Scores

| Area | Score 1-10 |
|-------|-----------|
| Structure | 6 |
| Quality | 6 |
| Architecture | 7 |
| Testing | 8 |
| Security | 8 |
| Docs | 5 |
| Packaging | 6 |
| Overall | 7 |

## Bottom line

The refactor is a genuine improvement with a clean facade and strong safety layers; the test suite is green. The main
remaining debt is monolithic files, stale documentation, and incomplete packaging polish.

**Verdict: solid foundation, production-ready for the CLI use case; freeze feature work, fix monoliths and docs, resume orchestration work later.**
