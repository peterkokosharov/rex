# Documentation index

All documentation except `README.md`, `RELEASE.md`, `TESTING.md` and `AGENTS.md` (repository root) lives here.
Updated 2026-11-29 (cleanup step 1: README shortened, its detail sections moved to `docs/USAGE.md`,
`docs/PROTOCOLS.md` and `docs/CLAUDE-CLI-GATEWAY.md`). `tests/test_doc_links.py` checks that every link and every
document named here exists.

## Reading order for a new contributor

1. `README.md` - what ai-rex is, what works, install, quick start, where everything is documented.
2. `docs/AI-REX.md` - the `ai-rex` command in full (flags, environment, files, providers, MCP).
3. `AGENTS.md` - working rules for agents and contributors in this repository.
4. `docs/design/2026-11-28-rex-architecture.md` - the target architecture (library + thin apps) and its migration
   plan; `docs/plans/2026-11-29-cleanup-plan.md` - the cleanup steps that come first.
5. `docs/plans/2026-11-23-rex-gaps.md` - design record for permissions, hooks, edit, MCP, sessions, webfetch,
   context warning.
6. `RELEASE.md` and `TESTING.md` - how a release is built and how the tests run.
7. `docs/history/` - only when you need the background; nothing there is authoritative.

## Current documents

| Path | What | Status |
|------|------|--------|
| `README.md` | Overview, what works, install, quick start, documentation map | current |
| `RELEASE.md` | Release and packaging procedure | current |
| `TESTING.md` | Test prerequisites, one-command runner, suites | current |
| `AGENTS.md` | Rules for agents working on rex | current |
| `docs/AI-REX.md` | The `ai-rex` command: modes, flags, environment, exit codes, files, MCP, providers | current |
| `docs/REX-USER-GUIDE.md` | Plain-language user guide: install, the `rex` command, prompt commands, tools and permissions, pipes, config, troubleshooting | current |
| `docs/WINDOWS.md` | rex on Windows: portable install, PATH, all modes with status, uninstall | current |
| `docs/man/rex.1` | The man page of `rex` (roff): modes with status, files, environment, exit status | current |
| `docs/USAGE.md` | Install details, REPL, one-shot, guard, diagrams, skills, `AGENTS.md`, config file, permission rules | current (moved from README) |
| `docs/PROTOCOLS.md` | JSON-lines bridge (`--jsonl`) and ACP (`ai-rex acp`) | current (moved from README) |
| `docs/CLAUDE-CLI-GATEWAY.md` | `scripts/claude_cli_gateway.py` + `scripts/cgw/`: the `claude` CLI as an OpenAI-compatible endpoint; layout and deploy contract | current (moved from README) |
| `docs/CONNECTING-MODELS.md` | kiko, LiteLLM, direct providers, `rex.config` | current |
| `docs/AI-REX-AGENT-API.md` | In-process `ai_runtime_rex.api.Agent` for embedding | current |
| `docs/AGENT-PROFILES.md` | Layered agent instructions (profiles): tree, selection, own layers, task skills | current |
| `docs/AGENTS-TEMPLATE.md` | AGENTS.md template a project can drop in | current |
| `docs/CODE-STANDARDS.md` | Code style shared by the TUI toolkit and rex | current |
| `docs/guard-docker.md` | Run the guard in Docker on Linux: build, docker group, uid, network | current |
| `docs/MINT.md` | Linux Mint test runbook for an agent | current |
| `docs/testing/LINUX-RT-RUNBOOK.md` | Runbook for a non-Claude model: tests `rex rt` end to end on Linux Mint and Q4OS with tmux, evidence and report (helper `scripts/linux_rt_shots.py`) | current |
| `docs/testing/AGENT-START.md` | One-file start for a weak model (Nemotron in rex, OpenCode free models): safety rules, clone into `~/rex-rt-test`, then the Linux runbook | current |
| `docs/testing/opencode.json` | OpenCode permission template for that test (copy to `~/rex-rt-test/opencode.json`; no sudo, no push, no rm -r) | current |
| `docs/RENAME-AI-REX.md` | rex -> ai-rex rename: old/new names, migration, upgrade | current |
| `docs/RENAME-MAP.md` | Old path -> new path of the `ai_runtime_rex` refactor | partly superseded by the architecture doc |
| `docs/design/2026-11-28-rex-architecture.md` | Target architecture: `lib_runtime_rex` + thin apps, 21-step migration | current (design) |
| `docs/design/2026-11-28-rex-tui.md` | The `rex` TUI (toolkit) | current (design) |
| `docs/design/2026-11-28-rex-positioning.md` | Independent positioning review of the library idea | opinion |
| `docs/design/2026-11-28-banner-variants.md` | Start-up banner proposals | proposal |
| `docs/design/2026-11-29-rexlib-1.0.md` | rexlib 1.0: the AI-app library split out of rex, app budgets, step plan | current (design) |
| `docs/design/2026-11-30-tools-and-plugins-plan.md` | Tool packages and plugins above them: design and 6 stages | current (design) |
| `docs/design/2026-11-30-subagents-plan.md` | Sub-agents (`task` tool): design and 8 steps | current (design) |
| `docs/design/2026-12-02-cluster-edition.md` | rex cluster edition: remote help on a LAN via an MCP server in rex, 4 stages | current (design) |
| `docs/design/2026-12-04-lib-rex.md` | lib-rex: the rex runtime as a publishable library (`lib_runtime_rex`, `lib-runtime-rex`), 9 steps | current (plan) |
| `rust/README.md` | rexlib on the kiko Rust kernel: kit for the rexlib phase (plan, steps R01-R09, rules, budgets, gates) | current (plan) |
| `docs/design/2026-12-04-security-manager-and-capabilities.md` | Security manager and capabilities: typed actions, default deny, profiles, capability add-ons with manifests, logging and identity base services, bash last resort, 17 steps | current (design) |
| `docs/design/STATUS.md` | Status table of both plans and open review items | current |
| `docs/DESIGN-orchestration.md` | Orchestration design (sub-agents as processes, revision 3) | design, partly built |
| `docs/plans/2026-11-29-cleanup-plan.md` | Cleanup of ai-rex before the TUI: ordered steps, one job each | current (steps 1-15 done) |
| `docs/plans/2026-11-29-rex-tui-plan.md` | Build plan for the `rex` TUI: engine events, streaming chat, permission dialog, status line, panels | current (plan, not started) |
| `docs/plans/2026-11-23-rex-gaps.md` | Permissions, hooks, edit, MCP, sessions, webfetch, context warning | mostly implemented |
| `docs/HOOKS.md` | Host events for plug-ins, hook payloads, blocking rules, re-injection after compaction | implemented |
| `docs/plans/2026-11-23-gateway-tool-calling.md` | Tool calling through `scripts/claude_cli_gateway.py` | implemented |
| `docs/plans/2026-11-23-debian-packaging.md` | Debian packaging plan | see `RELEASE.md` for the current procedure |
| `docs/architecture/role-based-agent-architecture.md` | Original v1.0 design with a status block | design text partly superseded |
| `docs/architecture/process-globals.md` | Process-wide shared state and the decision for each | current |
| `docs/architecture/gemini-review-procedure.md` | How to run `scripts/review_architecture.py` | current |
| `docs/websearch/DESIGN.md` | Web search engines design | current |
| `docs/TODO-IDE-PANELS.md` | IDE side panels task (its `IDE-VSCODE` and `IDE-ACP` pages are deliverables, not written yet) | open task |
| `docs/TODO-WEB-UI.md` | Browser UI task, phases P1-P4 | open task |
| `docs/TODO-ENTERPRISE.md` | Enterprise edition (storage interface, oversight, approvals, audit) to add later without touching the core | open task |
| `docs/REVIEW-PROCEDURE.md` | How an independent review is run | current |

## Reviews and reports (records, not maintained)

| Path | What |
|------|------|
| `docs/flint-review.md` | Flint review 2026-11-28. Its "missing docs" list mostly names files of the kiko and the toolkit repositories, which the rex docs cite as plain text; only the IDE task deliverables are really missing |
| `docs/nemotron-ultra-review.md` | Nemotron Ultra review 2026-11-28 (runtime vs orchestration split) |
| `docs/REVIEWS-SUMMARY-2026-12-03.md` | Summary of the 2026-12-03 independent review wave (Big Pickle, DeepSeek, Flint, Iceman) plus the performance smoke and the no-tools fix experiment |
| `docs/BIG_PICKLE_REVIEW.md` | Big Pickle review 2026-12-03 (installed product, verdict 7.5, R1-R6 / D1-D6) |
| `docs/DEEPSEEK_REVIEW.md` | DeepSeek review 2026-12-03 (dependency drift, dead security package, cross-check with Big Pickle) |
| `docs/FLINT_REVIEW_2026-12-03.md` | Flint review 2026-12-03 (core engineering good; docs/CLI drift; overall 6) |
| `docs/ICEMAN_REVIEW_2026-12-03.md` | Iceman review 2026-12-03 (security-conscious codebase, real defects R1-R3, overall 7.5) |
| `docs/PERF-claude-in-kiko-vs-rex-rt-2026-12-03.md` | Performance smoke: `claude-in-kiko` vs `rex rt` (nemotron-ultra); ~33 MB RSS vs ~218 MB |
| `docs/PARITY-rex-vs-goose-2026-12-03.md` | Smoke race (orchestrator, opus pair): rex vs goose, task smoke.md; both DONE + independent check PASS |
| `docs/REPORT-no-tools-tool-json-fix-2026-12-03.md` | Report of the local `--no-tools` tool-JSON fix experiment (detector + nudge); tested 3/3, not committed |
| `docs/mint-baem-free-review.md` | Review 2026-11-28 on Mint |
| `docs/mint-test-report.md` | Mint test run 2026-11-28, all 8 tests pass |
| `docs/REVIEW-2026-11-24.md` | Review 2026-11-24 |
| `docs/reviews/` | Step reviews (orchestration design, step 0 code review) |
| `docs/bug1.md`, `docs/report-work.md` | Single bug and work reports |

## Historical

| Path | What |
|------|------|
| `docs/history/original-task.md` | The original task statement |
| `docs/history/model-classes.md` | 30-class model taxonomy design, never built |
| `docs/history/gemini-review.md` | One-off review of an early draft of the architecture doc |
| `docs/history/native-BUILD-NOTES.md` | Old notes on the Windows 7 / 10 build machines for `native/` (Bulgarian; current guide: `native/README.md`) |
| `docs/history/research/aider-deep-research.md` | Aider analysis (Bulgarian) |
| `docs/history/ocs/` | Early research, plan and architecture notes (HTML, partly Bulgarian) with diagrams |
