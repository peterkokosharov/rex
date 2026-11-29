<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-opus-5-5
Licensed under MIT License
-->

# ai-rex cleanup plan (before the rex TUI)

Date: 2026-11-29. Branch `refactor/ai-runtime-rex`. Status: **steps 1-15 done**.

The owner approved a big cleanup of ai-rex before the `rex` TUI is built. This plan orders the work into small
green steps; each step is **one future agent job** with a "done when". It comes *before* the library migration of
[design/2026-11-28-rex-architecture.md](../design/2026-11-28-rex-architecture.md) section 7 and overlaps it only
where stated (the overlap is marked "= arch step N").

## Inputs

- Reviews 2026-11-28: [flint-review.md](../flint-review.md), [nemotron-ultra-review.md](../nemotron-ultra-review.md),
  [mint-baem-free-review.md](../mint-baem-free-review.md), [REVIEW-2026-11-24.md](../REVIEW-2026-11-24.md),
  [reviews/step0-code-review-opus.md](../reviews/step0-code-review-opus.md); test run
  [mint-test-report.md](../mint-test-report.md).
- Architecture: [design/2026-11-28-rex-architecture.md](../design/2026-11-28-rex-architecture.md) (coupling list
  C1-C22, target layout, 21-step migration), [design/2026-11-28-rex-tui.md](../design/2026-11-28-rex-tui.md).
- SonarQube, local server, project `rex`, read 2026-11-29 through the read-only web API: 684 open issues (1 bug,
  13 vulnerabilities, 670 code smells; security hotspots not readable with the token, HTTP 403). Largest groups:
  S9073 composite test assertions 381 (tests only), S3776 cognitive complexity 105, S1192 duplicated literals 46,
  S5778 exception tests 38, S8786 regex backtracking 15.
- Baseline suite on Windows 11, Python 3.14, pytest 9.2: **1569 passed, 42 skipped, 4 deselected, 259 subtests,
  1066 warnings, 566 s** (commit 2011a73).

## Review findings checked against the tree (not all reviewer claims hold)

| Claim | Fact (2026-11-29) |
|---|---|
| ~10 docs referenced by the README do not exist (Flint) | False for the README. The names (`INSTALL.md`, `MODELS.md`, `API-CONTRACT.md`, `CLAUDE-CHAIN-WINDOWS.md`, `FULL-PORT-PLAN.md`, the toolkit design doc, the kiko design note) are files of the **kiko** and **the toolkit** repositories, cited as plain text naming that repository. `IDE-VSCODE.md` / `IDE-ACP.md` are deliverables of an open task. `mint-test-report.md` exists. A link test now guards this (step 1). |
| `__pycache__` tracked in git (Mint) | False: `git ls-files` lists none; `.gitignore` covers it. |
| `ai-rex` wrapper not executable (Mint) | Fixed earlier: mode 100755 in the index. |
| `packaging/vendor` duplicates `vendor/kikolib` (Flint, Mint) | False: `packaging/vendor/pkgkit` is a different library (the zip builder), pinned and hash-checked. Both stay. |
| pytest not installed (Nemotron) | Environment, not code: `TESTING.md` sets up `.venv-test`. |
| README "smart tool_choice" | Stale: tools are always offered (`loop.py` `enable_tools = True`). Removed from the README in step 1. |
| 1041 `__package__ != __spec__.parent` warnings | True (1066 here). Seen in modules imported through the `runtimelib` alias finder; step 3. |

## Rules for every step

- One step = one agent job = one commit (or a short series), on `refactor/ai-runtime-rex`.
- **Tests before moves:** a step that moves or splits code first makes sure tests pin the behaviour it touches.
- **No behaviour change unless the step says so.** Public API stays compatible: `ai_runtime_rex.api.Agent`, the CLI
  flags and modes (`-m runtime`, `--jsonl`, `--acp`), `rex.config` keys, the JSONL and ACP wire formats.
- Where an import path moves, the old path keeps working for one release through a same-object alias (the
  `runtimelib` pattern) or a re-export; monkeypatch targets in tests keep resolving.
- After each step run the **full** suite: `.venv-test/Scripts/python.exe -m pytest -q -p no:cacheprovider < /dev/null`
  under a timeout; report a stall by test name. Totals must not drop (skips may not grow without a reason).
- Production code: Python standard library only. Do not edit `scripts/claude_cli_gateway.py` before step 15
  (another agent works on it for kiko). Update README / `docs/INDEX.md` in the same commit as the change.
- Commits: local identity, trailer `AI-Models: <model id>`; never push, pull or fetch.

## Steps, ordered by risk

### 1. Sonar bug and security items, docs fixes, README trimmed - DONE (2026-11-29)

- `core/agent/context.py` `clamp_ratio`: `ratio != ratio` (S1764) -> `math.isnan(ratio)`; same behaviour.
- `core/permissions/rules.py` `store_path`: SHA-1 (S4790) only names the per-workspace store file; switching to
  SHA-256 would orphan existing stores, so it stays with `usedforsecurity=False` and a justified `NOSONAR`.
- `core/guard/__init__.py` `--tmpfs /tmp`, `/var/tmp` (S5443): paths inside the container, private tmpfs; justified.
- S3516 at `runtime/__main__.py` (`print_allow_buffer`, `cmd_help`, `cmd_model`, `cmd_context`) and
  `scripts/install_ai_rex.py` `main`: exit-code / command-registry protocol, constant 0 is by design; justified.
- README 622 -> ~150 lines, honest "what works / not done"; detail sections moved unchanged to
  [USAGE.md](../USAGE.md), [PROTOCOLS.md](../PROTOCOLS.md), [CLAUDE-CLI-GATEWAY.md](../CLAUDE-CLI-GATEWAY.md);
  `docs/INDEX.md` lists every current document; pointers in other docs updated.
- New tests: `tests/test_sonar_step1.py` (the three behaviour pins), `tests/test_doc_links.py` (links and indexed
  documents exist).

### 2. Safety nets (tests only) = arch steps 1-2

Add `tests/test_layering.py` (ast scan: library imports no UI / third party, no `signal.signal`, `atexit.register`,
`print(` in engine modules; today's violations C1-C18 allow-listed so it is green on day one), and
`tests/test_public_api.py`: snapshot of `ai_runtime_rex.api.__all__` and the `Agent` signature, the `ai-rex --help`
flag set, `rex.config` section and key names (`BACKEND_KEYS` etc.). Extend `tests/test_jsonl_bridge.py` with a
`python -P -m runtime --jsonl` ready/bye smoke on a fake LLM if not already covered.
**Done when:** the three tests exist, are green, and fail when a public flag, key or `Agent` parameter is renamed
(checked once by a throw-away edit).

### 3. Import hygiene and test configuration - DONE (2026-11-29)

Result: cause confirmed (importlib stamped the alias spec on the real module); `_AliasLoader.exec_module` restores the
real spec; warnings 1066 -> 0 in the full run; embed.py and taskspawn.py import `ai_runtime_rex.core`; the two asyncio
test files use `asyncio.run()`, pytest-asyncio dropped; `test_launched_gui_like_child...` made load-independent
(bash start-up alone takes 3-25 s on this machine).

The `runtimelib` / `rex_runtime_lib` alias finders return the real `ai_runtime_rex.core.*` module but importlib then
sets the alias spec on it, so `__spec__.parent` no longer matches `__package__` (probable source of the ~1066
DeprecationWarnings; verify first). Fix the loader so the real module keeps its own `__spec__` (alias entry only in
`sys.modules`), switch the remaining production imports of `runtimelib` (C18 `runtime/embed.py`, C19
`orchestrator/taskspawn.py`) to `ai_runtime_rex.core`. Two test files use `@pytest.mark.asyncio`
(`test_orchestrator_spawn.py`, `test_websearch.py`); `pytest-asyncio` is in the Windows `.venv-test` (it warns that
`asyncio_default_fixture_loop_scope` is unset) but was missing on Mint (unknown-marker warnings). Rewrite those tests
with `asyncio.run()` and drop `pytest-asyncio` from the dev extras, so every machine runs them the same way.
**Done when:** the suite shows fewer than 50 warnings, none of them `__package__ != __spec__.parent`; a test asserts
`runtimelib.X is ai_runtime_rex.core.X` and that the real module's `__spec__.name` starts with `ai_runtime_rex.`.

### 4. Remaining low-risk Sonar items outside the monoliths and the gateway - DONE (2026-11-29)

Result (baseline before the step: 1584 passed, 42 skipped, 4 deselected, 259 subtests, 556 s). Fixed in code: S5713
(7 redundant exception classes), S7632, S1871, S108, S1481, S3358 (4), S1192 (constants in `bash.py`, `shellsetup.py`,
`allow_buffer.py`, `cliconfig.py`, `oneshot.py`, `guard/__init__.py`, orchestrator URL default), S6353 (`re.ASCII`),
S125, S1135, S6389 (bidi character written as `‮` escape in the test data), S8786 (`shell_family` uses `rstrip`;
`_OPTION_LINE`, the AGENTS.md profile line, `_SIZE_RE` and the Bing/DuckDuckGo title regexes made linear; timing and
behaviour tests in `tests/test_sonar_step4.py`). Justified with a short `NOSONAR` comment: S5332 (scheme checks and
loopback defaults), S5754 (worker-thread / remove-trace catch-alls), S8572 (user-facing one-line errors without a
traceback), S5886 (`dataclasses.replace` keeps the type), S1172 / S7503 (interface signatures), S7504 (snapshot copies
before mutation), S1940 (`not x > 0` rejects NaN), S7483, S1192 in the declarative rule tables, S8786 in
`tools/run_tests.py`. Already gone after earlier steps: S1186 (`exec_module` is no longer empty), S1764. Not touched:
test-style rules (S9073, S5778, S8997, S9083, S5906, ...) and `loop.py`, `rules.py`, `runtime/__main__.py`,
`claude_cli_gateway.py`. The Sonar count drops after the next scan.


S5713 redundant exception classes (loop.py:859, mcp:328, install_ai_rex:475, providers:73, skills:76, diagram:120,
config/sources:148, config/config:120), S1186 empty `exec_module` in `runtimelib` (comment), S7632 suppression
syntax `runtime/oneshot.py:258`, S1871 `config/schema.py:45`, S5886 return types `context.py:170,232`, S108 empty
block `install_ai_rex.py:567`, S5754 `embed.py:180` / `install_ai_rex.py:437`, S8786 regex backtracking
(`bash.py:104`, `rexconfig.py:53`, `profiles:41`, `rules.py:761,762,1010,1116`, `context.py:37`, engines; each with
a timing test on a long pathological input before the regex changes), S5332 `http://` (loopback defaults and
user-given URLs: justify), S6389 bidi characters in `tests/test_mcp_hardening.py` and the MCP fixture (intended test
data: justify), S1192 duplicated literals in non-monolith files. S9073 / S5778 (test style, 419 issues): no bulk
rewrite; new tests follow the rule.
**Done when:** those rules have no open issue outside `loop.py`, `rules.py`, `runtime/__main__.py`,
`claude_cli_gateway.py` and tests style rules after the next Sonar scan; suite green.

### 5. Bug fixes with a stated behaviour change: endpoint URL, key leak, zip marker - DONE (2026-11-29)

Result (baseline before the step: 1591 passed, 42 skipped, 4 deselected, 259 subtests, 412 s). `core/llm/client.py`:
`_api_root()` keeps a base URL with a path as given (+ `/chat/completions`, `/models`, query string kept for Azure),
a bare host gets `/v1`; LiteLLM's `/model/info` probe stays at the host root. `envconfig.detect_provider`: a
`googleapis.com` URL ending in `/openai` is `openai`. `envconfig.resolve_endpoint`: the backend's `api_key_env` comes
before `AI_REX_API_KEY` (key isolation; `make_llm` gets the resolved value, so no fallback there). Zip:
`packaging/app.toml` ships `packaging/ai-rex-install.marker` as `rex/.ai-rex-install`; `profiles.install_dir` now
uses the same upward search as the allow buffer and rex.config (it looked only at `parents[4]`, the installer
layout). Tests: `tests/test_step5_fixes.py` (URL table, key isolation, marker in `app.toml`, both install layouts,
a real zip build that reads `rex\rex.config`). Docs: `CONNECTING-MODELS.md`, `AI-REX.md`, `rex.config.example` (new
`[backend.gemini-openai]`), `packaging/README-win.txt`, `RELEASE.md`. `tests/test_rex_config.py`: the old precedence test (env key beats
the file's `api_key_env`) now pins the new order. Public API snapshot unchanged. After: 1613 passed, 42 skipped,
4 deselected, 259 subtests, 340 s.


- OpenAI wire format, base URL as given: `core/llm/client.py` today strips any trailing `/v1` and appends
  `/v1/chat/completions` and `/v1/models`, so `https://generativelanguage.googleapis.com/v1beta/openai/` cannot be
  used. New rule: a base URL with a path is used as given + `/chat/completions` (+ `/models`); a base URL without a
  path (`http://127.0.0.1:4000`, every existing config) still gets `/v1` (compatible). `.../v1` keeps working.
- `AI_REX_API_KEY` is sent even to a backend whose `api_key_env` names another variable
  (`runtime/providers.py:441`, check `envconfig.py` order too): a backend with `api_key_env` uses only that
  variable.
- The Windows zip has no `.ai-rex-install` marker, so the portable folder is not recognised (allow buffer, profiles,
  `rex.config` lookup fall back to the checkout paths): add the marker through `packaging/app.toml` or the zip
  build, after checking where `install_folder()` expects it relative to `rex/`.
**Done when:** tests for each (URL table incl. the Gemini OpenAI-compatible URL; key isolation; zip manifest holds
the marker) are green; `docs/CONNECTING-MODELS.md` and `docs/AI-REX.md` updated in the same commit.

### 6. Remove the native Gemini provider (owner policy: upstream OpenAI format only; kiko did the same) - DONE (2026-11-29)

Remove the `gemini` adapter from `runtime/providers.py` (schema conversion, `thoughtSignature`, `x-goog-api-key`);
keep native Anthropic. `--provider gemini` / `provider = gemini` becomes a clear usage error naming the OpenAI-compatible
URL; `auto` with a `googleapis.com` host selects `openai`. Behaviour change, stated in the release note.
**Done when:** Gemini works through `--base-url https://generativelanguage.googleapis.com/v1beta/openai/` in a
recorded-fixture test; Gemini-adapter tests removed or turned into the usage-error test; docs updated.

Result: native adapter, schema conversion and its tests removed; `provider = gemini` kept as a shortcut for the OpenAI-compatible endpoint (decision: map, not error; a raw YAML `liteLLM.provider: gemini` is an error naming the new form). `tests/test_step6_gemini.py` holds the mapping tests and the recorded-fixture run. Suite: 1614 passed, 42 skipped, 4 deselected, 259 subtests, 321 s.

### 7. Global mutable state - DONE (2026-11-29)

`AgentLoop._instructions` class attribute -> instance attribute (test: two loops do not share it);
`READ_TRACKER` global -> one `ReadTracker` per loop, passed to the file tools (the module global stays as the
default for old callers); config singleton: add an explicit `reset_config()` for tests and document who may call
`get_config()` (full removal = arch step 10, C8).
**Done when:** a test runs two `AgentLoop`s in one process with different instructions and read state; suite green.

### 8. Split `core/agent/loop.py` (1111 lines) - DONE (2026-11-29)

First add tests for `_execute_tool_calls` paths that lack them (denied, hook-blocked, tool error, interrupt, unknown
tool, malformed arguments). Then move tool-call execution into `agent/tool_calls.py` (the 150-line nested method
becomes a small pipeline: parse -> permission -> pre-hook -> run -> post-hook -> result message), the LLM turn /
streaming into `agent/llm_turn.py`, and the dead `enable_tools` branch (S5797) out. `AgentLoop` keeps every public
method and attribute; names that tests patch stay reachable from `loop`.
**Done when:** `loop.py` < 500 lines, no function over cognitive complexity 25, suite green with unchanged tests.
**Result:** characterisation tests first (`tests/test_tool_calls_characterisation.py`, green before and after). New
modules in `core/agent/`: `tool_calls.py` (parse -> gate -> pre-hook -> run -> post-hook -> message, result
formatting), `llm_turn.py` (request, streaming, usage, truncation retry, nudges), `markup.py` (leak detection,
`MarkupFilter`, `StreamGuard`, unchanged), `prompt.py` (system prompt), `context_status.py` (context accounting mixin
of `AgentLoop`). `loop.py` 478 lines and re-exports every moved name; `enable_tools` dead branch gone; S5713 fixed in
`_complete_arguments`. Prints, `atexit` and `signal` stay in `loop.py`, so the layering ALLOWED list is unchanged.

### 9. Split `core/permissions/rules.py` (1360 lines) - DONE (2026-11-29)

Move bash command parsing / wrapper normalisation into `permissions/bash_parse.py`, the persistent store
(`store_path`, `load_store`, save) into `permissions/store.py`; rule matching stays in `rules.py`, which re-exports
the moved names. Break up the 120-complexity function at `rules.py:190`.
**Done when:** `rules.py` < 600 lines, every old `rules.X` name still importable, suite green.
**Result:** characterisation tests first (`tests/test_permission_rules_characterisation.py` plus the golden fixture
`tests/fixtures/permission_rules_golden.json`: exact parser and `evaluate` output for 174 hand-picked and 250 seeded
random commands, written from the old code; green before and after). `permissions/bash_parse.py` (805 lines): scanning,
wrapper stripping, deny subjects, `allow_blocker`, `too_complex`; `scan_bash` (complexity 122) is now a small
`_Scanner` class, `_strip_wrappers`, `_inner_commands`, `deny_subjects` split into helpers. `permissions/store.py` (90
lines): `store_path` (SHA-1 name with `usedforsecurity=False` unchanged), `load_store`, `save_store`. `rules.py` 599
lines, re-exports every moved name (stdlib modules `hashlib` / `json` are no longer attributes of it); `evaluate` and
`_glob_to_regex` split. No function in the three files over cognitive complexity 25; all other definitions
AST-identical; public API snapshot and layering ALLOWED unchanged.

### 10. Split `runtime/__main__.py` (1263 lines) - DONE (2026-11-29)

Into `runtime/cli_args.py` (argparse), `runtime/setup.py` (config assembly, guard / local choice),
`runtime/repl_commands.py` (`register_core_commands`, the 140-complexity function), keeping `runtime/__main__.py`
as `main()` + dispatch. Module names chosen so they can later move as-is to `ai_runtime_rex/core/` (arch step 15).
Config key literals (S1192) become constants.
**Done when:** `__main__.py` < 400 lines, `python -m runtime --help` output byte-identical to before, suite green.
**Result:** characterisation tests first (`tests/test_main_cli_characterisation.py` plus the golden fixture
`tests/fixtures/main_cli_golden.json`: `--help`, the argument table and argparse errors, `main()` dispatch, one-shot
`Options`, fake-LLM one-shot and chat runs, `--show-config`, every usage error exit, all core slash commands, the REPL
line loop, `run_interactive`, module state; green before and after). New modules in `runtime/`: `cli_args.py` (150
lines: parser in six flag groups, `--help` byte-identical at 80/100/200 columns), `setup.py` (307: `load_config`,
`apply_endpoint_flags`, `apply_cli_flags`, shell / tool mode / permission store / allow buffer, `--show-config`;
usage errors raise `UsageError`, printed as `ai-rex: ...` exit 2; config key constants), `repl_commands.py` (484: one
`_cmd_NAME(config, args)` function per slash command, `/chat` as `_ChatView` + `_chat_loop`), `repl_helpers.py`
(242: `TerminalAsker`, context warnings, launch-line detection, completion), `repl_state.py` (56: `_REPL_LOOP`,
`_ASKER`, context and model caches; `runtime.__main__` forwards these names to it with data descriptors so tests and
`python -m runtime` share one state). `__main__.py` 340 lines: `main()` (BrokenPipe -> 141), `_main` / `_run` /
`_dispatch`, `run_interactive` (tty restore, atexit) and the REPL loop; it re-exports every old name. No function
in the six files over cognitive complexity 25 or 60 lines; `apply_shell_choice` (8 parameters) moved unchanged,
its tests pass all of them by keyword. Public API snapshot and layering ALLOWED unchanged.

### 11. Cognitive-complexity hot spots (one sub-job per file, any order) - DONE (2026-11-29)

`runtime/oneshot.py:164` (63), `runtime/envconfig.py:58` (58), `core/mcp/cliconfig.py:112` (54),
`core/tools/fileops.py:269` (56), `guard/entrypoint.py:142` (99), `core/acp/server.py:378` (49),
`runtime/providers.py` (5 functions 24-38), `core/agent/instructions.py:79` (38), `core/agent/context.py:91` (41),
`core/tools/bash.py:239,423` (41, 31), `core/permissions/allow_buffer.py:435` (33), `runtime/rexconfig.py` (32, 34).
Pure refactors behind existing tests (add missing ones first).
**Done when:** each listed function is <= 25, suite green after every sub-job.
**Result:** characterisation tests first (green before and after): `tests/test_step11_characterisation.py` with
the golden file `tests/fixtures/step11_golden.json` (`resolve_endpoint` 700 seeded cases, `rexconfig.parse`, the
Anthropic request / event adapter, `resolve_context_window_info`, `compact_messages` 150 seeded conversations,
`resolve_shell` full input product, MCP `parse_file` / `apply`), `tests/test_oneshot_characterisation.py`,
`tests/test_acp_prompt_worker.py`, `tests/test_guard_entrypoint_handlers.py`,
`tests/test_fileops_grep_characterisation.py`. Every listed function is now <= 25 (measured with the
`cognitive_complexity` package, Sonar's rule): `run_oneshot` 62 -> input / sink / `_Run` callbacks / agent run /
answer writer; `resolve_endpoint` 72 -> a `_Sources` layer helper and one helper per value (signature unchanged);
`parse_file` 55 / `apply` 30 -> file reader, entry builders, server collection; `FileOpsTool._exec_local` 56 -> one
method per operation, grep helpers; guard `create_server` 99 -> a `_Tools` class (one method per JSON-RPC name, one
git runner); `_prompt_worker` 41 -> one event handler plus tool start / end; `anthropic_request` /
`anthropic_events` -> message conversion and an `_AnthropicStream` state class; `load_instructions` 38,
`resolve_context_window_info` 41 -> one helper per source; `resolve_shell` 41 -> `_exact_shell` + `_ShellLookup`;
`run_tree` 31 -> `_PipeReader`, `_start_tree`, `_wait_tree`; `allow_command` 32; `rexconfig._check` 32 -> a check
table, `parse` 33 -> ini reader + section reader. Also split while there (code-shape): `compact_messages` (three
passes) and `GitTool._exec_local` (argument builders + runner). `_WinJob` moved unchanged to `core/tools/winjob.py`
(`bash._WinJob` is the same object) so `bash.py` shrinks. Messages, origins texts and their order unchanged; public
API snapshot and layering ALLOWED unchanged; `tests/test_code_shape.py` ALLOWED 46 -> 37 entries.

### 12. Package seams: decide and move (with shims) - DONE (2026-11-29)

| Folder | Decision |
|---|---|
| `ai_runtime_rex/` | stays: the one namespace (engine now, apps later) |
| `runtime/` | stays as the command module (`-m runtime` is a public contract of the C++ TUI, the Qt GUI, the web front-end, C22) until arch step 21 |
| `runtimelib/`, `rex_runtime_lib/` | shims; emit a `DeprecationWarning` once on import (not in our own code paths); removed at arch step 21 |
| `orchestrator/` | moves to `ai_runtime_rex/extras/orchestrator/` (owner decision 2026-11-28); `orchestrator` stays a shim; packaged |
| `core/rex.py`, `core/permissions/policy.py` + `executor.py` | move to `ai_runtime_rex/extras/` (legacy `REX` facade and old permission system, C14); shims left |
| `native/` | stays: C++ source of the optional ctypes helper (`core/native`) with a Python fallback; add an English `native/README.md`, move the Bulgarian `BUILD-NOTES.md` to `docs/history/` |
| `vendor/kikolib/` | stays, pinned and unmodified (single source = kiko repo) |
| `packaging/vendor/pkgkit/` | stays (zip builder, not a duplicate) |

One version source (C21): `ai_runtime_rex/__init__.py`, read by `pyproject.toml`, `packaging/app.toml`
(`version_file`) and the shims. The library package `lib_runtime_rex` itself is **not** created here: that is arch
Phase 2 (steps 12-14) after this cleanup.
**Done when:** imports through every old path still work (alias identity test), the wheel contains `extras`,
versions agree (test), suite green.
**Result:** `orchestrator/*` -> `ai_runtime_rex/extras/orchestrator/` (with `policy.yaml.example` as package data),
`core/rex.py` -> `extras/rex.py`, `core/permissions/policy.py` + `executor.py` -> `extras/permissions/` (git
renames, imports made absolute). Old paths are same-object aliases that warn once (`DeprecationWarning` at the
importer): `ai_runtime_rex/_shim.py` holds the table of moved modules and names and an alias finder, installed by
`ai_runtime_rex/__init__.py`; `core/__init__.py` and `core/permissions/__init__.py` serve the moved names (`REX`,
`AgentRole`, ..., `DefaultPermissionPolicy`, ...) through a module `__getattr__`, so `core` never names `extras`
and importing core loads no extras. `orchestrator/`, `runtimelib/` and `rex_runtime_lib/` are thin shims on the
same helper and warn once; `runtime/`, `envconfig.py`, `scripts/review_architecture.py` and the orchestrator now
import `ai_runtime_rex.core` directly (`import ai_runtime_rex.core as runtimelib` keeps the `cli.runtimelib`
monkeypatch targets). One version source: `ai_runtime_rex/__init__.py` 0.3.0 (was 0.1.0 there); `pyproject.toml`
`dynamic = ["version"]` (attr), `packaging/app.toml` `version_file`, `packaging/build-deb.sh`, `core`, the shims
and `extras.orchestrator` read it. `native/` stays with an English `native/README.md`; `BUILD-NOTES.md` ->
`docs/history/native-BUILD-NOTES.md`; the CMake / Makefile / deb / zip outputs of the native library now go to the
loader folder `ai_runtime_rex/core/native/` (they still pointed at the old `runtimelib/native`, where nothing
loads it). `vendor/kikolib` and `packaging/vendor/pkgkit` unchanged. Orchestrator `_run_subagent` (75 lines)
split into the run, `_subagent_loop` and `_finish_subagent`; the C19 fallback imports in `taskspawn.py` removed.
Layering: rule `engine-imports-extras` (no allowance, own test), `rex` dropped from RANK; ALLOWED unchanged (the
moved files had no listed violations). Code shape: `guard/` in scope (no violations), entries moved to the
`extras/` paths, `_run_subagent` gone, orchestrator file 588 -> 583, `bash.py` 647 -> 646; 37 -> 36 entries.
Unused imports removed: `time` in `guard/entrypoint.py`, `subprocess` in `BashTool._exec_local`. New test:
`tests/test_step12_package_seams.py` (alias identity, warn-once at the importer, own code imports no old path,
core loads no extras, versions agree, `--version`, wheel package list).

### 13. Orchestration as its own layer (Nemotron finding) - DONE (2026-11-29)

Runtime keeps: loop, tools, sandbox, permissions, session, hooks, protocols. Moves to the orchestrator layer
(`ai_runtime_rex/extras/orchestrator`): the `task` tool (one implementation instead of `core/tools/taskspawn.py` +
`orchestrator/taskspawn.py`, registered only by the orchestrator), role configs (ORCHESTRATOR / CODER / ... from
`core/permissions/policy.py` and `~/.config/ai-rex/roles/`) as an orchestrator policy file, and the policy knobs:
an `AgentPolicy` value (`max_steps`, tool offering, tool_choice mode) passed into `AgentLoop` with today's
defaults (60 steps, tools always offered), settable from `rex.config` / env for the plain command. The layering
test forbids `core` -> `extras` imports. Depends on steps 8 and 12; coordinate with arch step 8 (tool wiring out of
the loop).
**Done when:** `core` has no orchestration code, `max_steps` comes from the policy, layering test green, suite green.
**Result:** `AgentPolicy` (frozen dataclass in `ai_runtime_rex/core/agent/policy.py`: `max_steps` 60,
`offer_tools` true, `tool_choice` `auto` | `required` | `none`, `tool_names` allowlist or None) is passed into
`AgentLoop(config, llm_client, tools, *, policy=, options=, **flat)`; without one it is `AgentPolicy.from_config`
(`agent.max_steps` / `agent.offer_tools` / `agent.tool_choice`). The type lives in the engine (core may not import
extras); the *values* for roles are owned by the orchestrator (`RolePolicy.agent_policy()`, new role field
`tool_choice`, read from `policy.yaml`). `LoopOptions` (same module) holds callbacks, services and identity; the
old flat keywords still work (`dataclasses.replace`, unknown keyword -> TypeError) and `tool_names=` sets the
policy allowlist, so no caller changed. `AgentLoop.__init__` 20 -> 6 parameters, 84 -> 55 lines (`_start` split
out). `llm_turn` sends `tool_choice` from the policy and the tool-less prompt when `offer_tools` is false (default
unchanged: tools always offered, `auto`). The `task` tool: `core/tools/taskspawn.py` deleted, one implementation in
`extras/orchestrator/taskspawn.py`; the old paths (`core.tools.taskspawn`, `core.tools.TaskSpawnTool`,
`core.TaskSpawnTool`, `create_taskspawn_tool`) are same-object aliases through `_shim` that warn once, and the names
left `__all__` of `core` / `core.tools` (a star import loads no extras). The tool now answers honestly in both
cases (`success` false, `status: not_implemented`, the request with role defaults, no invented agent id): it used
to claim "spawned"/"pending" without running anything; real delegation stays the TaskManager of
DESIGN-orchestration section 4. Orchestrator: sub-agent loop built with the role's `AgentPolicy` (step budget and
tool allowlist were written into config keys nobody read, so sub-agents got every tool and 60 steps), its
identity (`agent_id`, `role`, `depth`: before it ran as depth 0 and took Ctrl+C and SESSION_START), no `task`
tool (D4), and a fresh context (the task was appended twice). Roles from `~/.config/ai-rex/roles/`: no code read
that folder, nothing to move. Plain command: rex.config gains `[agent] max_steps, tool_choice` (env
`AI_REX_AGENT__*` wins; `runtime/setup.apply_agent_policy`); public API snapshot `SECTION_KEYS` updated
deliberately, `api.Agent` unchanged. `tests/test_orchestrator_spawn.py` un-parked and repaired (new import
paths, missing `subprocess` import and module-level `temp_dir` fixture, `ToolSchema` attributes, awaited
`cancel`, honest task results, `_run_subagent` replaced by a fake so no model is called, initialize test needs the
git fixture; plus a not-a-repo test): 22 passed. New tests: `tests/test_step13_characterisation.py` (7, written
and committed before the change), `tests/test_step13_orchestration_layer.py`. Code shape: three ALLOWED entries
deleted (`AgentLoop.__init__` params and lines, `TaskSpawnTool.execute`), orchestrator file 583 -> 569; layering
rule `engine-imports-extras` stays at zero.

### 14. Packaging and type checking - DONE (2026-11-29)

Python floor decision for packaging (`pyproject.toml` and the zip say 3.11, ruff/mypy target 3.12; arch section 6
proposes 3.12 everywhere): settle it once and make all four places agree. mypy: enable `disallow_untyped_defs` per
module, starting with the modules split in steps 8-10 and `api.py`; record the list in `pyproject.toml`.
**Done when:** `mypy` passes on the opted-in modules, a test checks the version floor agrees across files.
**Result:** *Python floor: 3.12 everywhere.* Reasons: the owner's platform rule is 3.12 or newer; ruff, mypy, the deb
package (`python3 (>= 3.12)`), the Docker image and the arch design already said 3.12, only `pyproject.toml`,
`install.sh`, `install_ai_rex.py`, `packaging/app.toml` and CI (3.11 in the matrix) said 3.11, and nothing in the
tree needs 3.11 (so the lower floor bought nothing but an untested promise). Changed: `requires-python >=3.12`,
`MIN_MINOR=12`, `MIN_PYTHON = (3, 12)`, `app.toml min_python = "3.12"`, CI matrix 3.12 + 3.14, README / USAGE /
websearch design text, RELEASE note. `tests/test_python_floor.py` checks pyproject (requires-python, ruff, mypy),
install.sh, app.toml, CI matrix (lowest entry), Dockerfile, deb Depends and the prose in README / USAGE / TESTING
against `install_ai_rex.MIN_PYTHON`. (`vendor/` pkgkit says "3.11+" for its own build; vendored, left alone.)

*mypy:* the default is now strict (`disallow_untyped_defs = true`, `warn_return_any`, `explicit_package_bases`,
`mypy_path = vendor`, `files = ["ai_runtime_rex", "runtime"]`, `follow_imports = silent`). **84 of 104 modules are
done and pass** (all of steps 8-13, `api.py`, `runtime/setup.py`, `cli_args`, `repl_commands`, `oneshot`, `commands`,
`permissions/*`, `agent/*`, `tools/{base,bash,edit,executor,fileops,git,registry,...}`, `extras/orchestrator/*`,
`runtime/{embed,providers,envconfig,shellsetup,rexconfig}`, ...). The other 20 are the one `[[tool.mypy.overrides]]`
list in `pyproject.toml` (`ignore_errors = true`): that list IS the to-do list. They fail on more than missing
annotations: Windows / POSIX only attributes (`procutil` killpg, `tools/diagram` O_DIRECTORY, `cli/tty`,
`repl_helpers` readline), the wrong completer type of `cli/readline` (also breaks `runtime/__main__`), Optional
handling and `Any` returns in `guard/` (2 modules, 41 errors), `mcp/` (11), `native/` (15), `config/{config,sources}`,
`llm/client`, `acp/server`, the web tools and `engines/merger`, `extras/rex.py`. Work them off one module at a time
(delete the name from the list when `mypy` is clean for it). Real fixes were annotations only, plus these tiny
no-behaviour changes: `AgentLoop` declares `_held_text` / `_last_finish` / `_mcp_manager` in `__init__` (the
`getattr` defaults were the same values), `agent/__init__` no longer imports `AgentState` twice, `runtime/commands.py`
imports `taskspawn` from its real home, `providers.py` uses `urllib.parse.urlparse`, `bash_parse._literal`
replaces a lambda default argument. `tests/test_mypy_typed_modules.py` (skips without mypy; install with pip in
`.venv-test`) fails if mypy fails, if a listed module is already clean, or if a module outside the list has errors.

### 15. Split `scripts/claude_cli_gateway.py` (1672 lines) - DONE (2026-11-29)

Only after the agent working on it for kiko has finished. Split into request parsing, prompt building, tool
envelope parsing / validation, process runner and HTTP server modules; fix its Sonar items (S6019 at 692, 891;
S5869 / S8786 at 206-211; S108 at 1650; S1192; complexity 25-51 in eight functions).
**Done when:** the gateway tests are unchanged and green, no function over 25.
**Result:** the script (1672 -> 239 lines) keeps the module docstring, `resolve_token`, argument parsing,
startup checks and `main` (split into `_parser`, `_checked_args`, `_unsafe_cli`, `_listen_error`, `_settings_note`)
and re-exports the package names; the code is the new package `scripts/cgw/` (11 modules, 12-277 lines: `errors`,
`request`, `schema`, `envelope`, `native`, `prompt`, `reply`, `turn`, `responses`, `process`, `server`; only
`native` and `process` are Claude specific, the rest is the generic core a future opencode adapter could share).
Characterisation first (commit 1/2, green on the old file): `tests/test_cgw_golden.py` replays the inputs the
existing gateway tests make (recorded into `tests/fixtures/cgw_corpus.json`: 118 replies, 26 prompts, 63 tool
specs, 18 command lines) plus reply variants, spec variants, seeded `check_args` / `validate_envelope` samples,
18 `run_tool_turn` scenarios with a fake clock and response bodies, against `tests/fixtures/cgw_golden.json`;
`tests/test_cgw_deploy.py` runs the script with `python -I` from the repo and from kiko's portable layout. AST
compare: 97 top-level definitions moved unchanged, 22 changed on purpose (the splits and the regex fixes below).
Functions split: `tool_spec` (`_parse_tool`, `_parse_choice`), `check_args` (`_check_object`, `_check_items`),
`validate_envelope` (`_validate_call`), `_native_run` (`_tag_at`, `_native_invoke`), `parse_native_inline`
(`_inline_candidate`, `_without_spans`), `render_tool_prompt` (`_render_messages`, `_assistant_turn`, `_rules`,
`_tool_lines`), `salvage_envelope` (`_trailing_envelope_text`), `run_tool_turn` + `_nudge_once` (class `_Turn`),
`run_claude` (`_cli_result`), `do_POST` (`_read_json_body`, `_complete`, `_send_stream`). Parameters: `build_command`
(`json_schema`, `dont_ask`, `no_slash`), `make_server` (`token`, `flags`, `max_concurrent`, `json_schema`) and
`run_tool_turn` (`run_kw`, `stats`, `clock`) take those as keyword options (unknown keyword -> TypeError); every
existing call works. Sonar: S6019 (lazy quantifier before an empty-matching alternative, fenced blocks) -> tempered
pattern; S8786 `_TAG_RE` (`\s*/?\s*`) and `FENCE_RE` (lazy group next to optional whitespace; the body is only used
stripped) rewritten; S5869 `[A-Za-z]` under IGNORECASE -> `[a-z]`; all four checked equal to the old patterns by a
fuzz run (1.4M strings, every code point for the header class); S108 empty `pass` branch in `main` gone; S1192
`invalid_request_error` / `tool_protocol_error` as constants. Largest values now: cognitive complexity 24
(`flatten_messages`, unchanged), 43 lines, 7 parameters. Gateway tests: 6 lines changed, assertions unchanged -
the patch targets moved to the owning module (`gw.process.kill_tree`, `gw.prompt.MAX_PROMPT_CHARS`,
`gw.turn.MIN_RETRY_SECONDS`); those three names are not re-exported, so a stale patch fails loudly. ALLOWED:
code shape 8 gateway entries deleted (33 -> 25), cognitive complexity 7 deleted (15 -> 8). No env scrub existed for
the claude child (the child inherits the environment), so none was moved; nothing was added.
**Deploy contract change (kiko):** same path and flags, but the installer must now also copy `scripts/cgw/*.py` to
`gateway/scripts/cgw/` (`docs/CLAUDE-CLI-GATEWAY.md`); an install of only the script stops at start with
`ModuleNotFoundError: No module named 'cgw'`. kiko-src was not edited.

## After the cleanup

Continue with the architecture migration (arch section 7): Phase 1 steps 3-11 (step 3 C9/C10 duplicates, 4 lazy
`core/__init__`, 5-7 side effects, 8 tool wiring, 9 workspace parameter, 10 explicit config, 11 one permission
system), then Phase 2 (`lib_runtime_rex`), Phase 3 (apps, `rex` TUI), Phase 4 (two wheels, shim removal), in the
owner's embedding order (the C++ TUI -> IntelliJ -> ERP copilot).

---

Sources: rex working tree `C:\private\rex`, branch `refactor/ai-runtime-rex`, commit 2011a73 (read 2026-11-29);
the review and report files listed under Inputs (all dated 2026-11-28 unless stated); SonarQube local server,
project `rex`, `api/issues/search` read 2026-11-29; baseline pytest run 2026-11-29.
