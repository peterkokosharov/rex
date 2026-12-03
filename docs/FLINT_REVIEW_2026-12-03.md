# Flint review — rex (refactor/ai-runtime-rex)

- **Date:** 2026-12-03
- **Branch:** refactor/ai-runtime-rex
- **Commit:** 0cb1b50255c4538e28278740f6c89f343fb874b9 (clean tree; only untracked `rex.config`, `uv.lock` present before I started)
- **OS:** Linux peterk-ThinkPad-L430 7.0.0-44-generic (x86_64), kernel 7.0.0-44-generic
- **Python:** 3.12.3
- **Model / tool:** Flint 40B Free via OpenCode
- **Scope:** read-only review of the working tree at that commit, plus docs-vs-code cross-checks performed by grep / file reads.

## Summary and verdict

The refactor branch is large and internally coherent where it counts: the Docker guard now runs in **copy mode** with
`--read-only`, `--cap-drop ALL`, `--network none`, tmpfs /tmp and no-new-privileges (confirmed in
`ai_runtime_rex/core/guard/copyvol.py:105` and `ai_runtime_rex/core/guard/__init__.py:123-133`), the in-process
`Agent` facade (`ai_runtime_rex/api.py`) and the `rex rt` → `rexlib.cli` + built-in `gateway.toml` wiring
(`ai_runtime_rex/rt/__main__.py`, `ai_runtime_rex/rt/parts.py`) are in place, and the context-compaction trigger is
confirmed at 90% of the current model window (`ai_runtime_rex/core/agent/context.py:9-10,25`, `COMPACT_RATIO = 0.9`).

The honest weaknesses are in the surrounding layer: documentation has drifted from the code in several concrete
places (stale `docs/INDEX.md`, an overstated "not done" list, a false `--allow`/`--deny` claim, a pytest pin that
does not match `pyproject.toml`), and the codebase still carries two generations of CLI/library surfaces
(`runtime/` + `rexlib/` + deprecated aliases) that will keep confusing contributors. Testing could not be executed in
this session (step 5 skipped per instructions); the last recorded suite run (`test-results.txt`) is from commit
7990882 and shows 743 passed / 37 skipped, i.e. slightly stale evidence for HEAD.

## Structure

Layout (`git ls-files`, 579 tracked files): `ai_runtime_rex/` (engine `core/`, env/config/embed `runtime/`, facade
`api.py`, optional layers `extras/`, `rt/`), `runtime/` (the `ai-rex` CLI app), `rexlib/` (the extracted stdlib
library: cli, gateway, loop, providers, storage, tools, wire, container), `runtimelib/` + `rex_runtime_lib/` +
`orchestrator/` (deprecated import aliases), `guard/` (container code), `native/`, `race/`, `packaging/`,
`scripts/`, `tests/`, `docs/`.

Positives: clean direction of dependency (the engine never imports `extras`; `ai_runtime_rex/__init__.py` docstring),
explicit setuptools package list with comments explaining past build breakage (`pyproject.toml`), single version source
(`ai_runtime_rex/__init__.py:8-10`, `packaging/app.toml` `version_file`), container isolation built on copy mode.

Concerns: (a) the repo hosts several coexisting generations of the same responsibility (e.g. `runtime/repl_*`,
`rexlib/rexlib/cli/repl`, `ai_runtime_rex/core/agent/loop`); (b) giant modules — `ai_runtime_rex/core/permissions/bash_parse.py`
(805 lines), `ai_runtime_rex/core/tools/bash.py` (602), `ai_runtime_rex/core/agent/loop.py` (492),
`ai_runtime_rex/core/permissions/allow_buffer.py` (497), `ai_runtime_rex/core/acp/server.py` (597), `ai_runtime_rex/core/mcp/__init__.py`
(578); (c) 181 test files / ~1,996 top-level `test_*` functions, with the recorded evidence slightly stale.

## Code quality

Strengths: per-instance agent state ("never class attributes: two agents in one process must not share it",
`ai_runtime_rex/core/agent/loop.py:96`), structured error types (`CopyError`), typed seams.

Weaknesses: heavy use of `Optional`/`Any` across the engine; `pyproject.toml` keeps a long mypy override list with
`ignore_errors = true` (pyproject `[tool.mypy]` overrides, ~25 modules); regex-based deny scan
(`ai_runtime_rex/core/tools/bash.py:583-590`, `_GIT_PUSH_RE`) documented as best effort; several `# NOSONAR` markers
instead of structural fixes.

## Architecture

The split (engine / runtime / api / extras / rt) matches the design docs and the engine never imports extras. The
guard is a separate container process (copy mode). ACP runs one rex child per session. Embedding via
`ai_runtime_rex.api.Agent` (run / stream / reset / close) is a thin facade over `runtime.embed.Session`.

Concerns: the fallback chain "no Docker → local tools behind the permission gate → `--local-tools` DEV ONLY →
`AI_REX_CLI__UNSAFE_LOCAL_TOOLS=false`" (`docs/AI-REX.md`, `ai_runtime_rex/core/agent/gate.py:110-111`) keeps several
switches that can silently change the security boundary; ACP answers every permission question `deny` until
mapped (`ai_runtime_rex/core/acp/server.py:420-424`).

## Testing

Per the review procedure step 5 (run the tests) I **skipped execution** (no test runner, no installs, no network). What I
read instead: `TESTING.md` (runner `python tools/run_tests.py`, one-suite commands, fakes-only, no network/Docker),
`tools/run_tests.py`, and the recorded `test-results.txt` (commit 7990882, Windows-11 / Python 3.14.7: attribution
suite PASS 1/1, python suite PASS 743 / FAIL 0 / SKIPPED 37, native suite "not run here: no C++ compiler").

Recorded state is slightly stale for HEAD `0cb1b50`. Static reading only: ~181 test files, ~1,996 top-level test
functions, fakes in `tests/fakes`, golden fixtures in `tests/fixtures`.

## Security

Strengths: container argv includes `--read-only`, `--cap-drop ALL`, `--network <mode>`, tmpfs /tmp + /var/tmp,
`--security-opt no-new-privileges`, `--user 1000:1000`
(`ai_runtime_rex/core/guard/copyvol.py:105`, `ai_runtime_rex/core/guard/__init__.py:123-133`);
`docker_guard.mode = mount` refused (`ai_runtime_rex/core/guard/copyclient.py:38-43`);
env scrubbing + secret-name deny for local tools (`ai_runtime_rex/core/tools/bash_util.py`, `ai_runtime_rex/core/security/sanitizer.py`);
key handling refuses secret keys in YAML (`ai_runtime_rex/runtime/rexconfig.py:52,271`,
`ai_runtime_rex/core/config/config.py:163-176`).

Concerns: the `git push` block is a regex-based best-effort guard rail that exists **only** in the local bash tool
(`ai_runtime_rex/core/tools/bash.py:434-439,583-590`) and is explicitly not a security boundary; the Docker guard
allows network when configured, and `GUARD_ALLOWED_DOMAINS` limits only `net.fetch`, not `bash`
(`docs/guard-docker.md:82-84`).

## Documentation

Extensive (`docs/` ~73 tracked files), but drifted: `docs/INDEX.md` does not list several existing docs
(`docs/design/2026-12-01-guard-copy-mode.md`, `docs/reviews/*`, `docs/bg/REX-USER-GUIDE.bg.md`,
`docs/research/2026-11-29-model-routing-and-cost.md`, ...); README's "Not done" list predates cleanup step 13
(the `task` tool moved to `ai_runtime_rex.extras.orchestrator`).

## Docs vs code

| # | Claim (source) | Evidence (`file:line`) | Verdict |
|---|---|---|---|
| 1 | "Needs Python 3.12 or newer (the installers need no pip)" | `pyproject.toml:5` `requires-python = ">=3.12"`, `install.sh:20-21`, `README.md:40` | ok |
| 2 | "Automatic context compaction at 90% of the model window" | `ai_runtime_rex/core/agent/context.py:9-10,25`, `ai_runtime_rex/core/agent/llm_turn.py:79`, `ai_runtime_rex/core/agent/loop.py:452` | ok |
| 3 | "Docker guard: read-only root, no capabilities, network off by default, copy mode" | `ai_runtime_rex/core/guard/copyvol.py:105`, `ai_runtime_rex/core/guard/__init__.py:123-133`, `ai_runtime_rex/core/guard/copyclient.py:9,38-43` | ok |
| 4 | "In-process API: `ai_runtime_rex.api.Agent` (run / stream / reset / close)" | `ai_runtime_rex/api.py` (`run`, `stream`, `reset`, `close`) | ok |
| 5 | "Sub-agent spawning (`task` tool) and the orchestrator pipeline: NOT DONE" | `README.md:33`; `ai_runtime_rex/core/tools/__init__.py:9-11` ("moved to ... extras.orchestrator (step 13)"), `ai_runtime_rex/extras/orchestrator/taskspawn.py` exists | stale |
| 6 | "`rex ui` and `rex web` are not built yet (one line, exit code 2)" | `ai_runtime_rex/cli/launch.py:27,30,222-231` (`EXIT_USAGE = 2`) | ok |
| 7 | "`rex doctor` checks: terminal, display, py-vision-free, `rex.config`, backend reachable (kiko 127.0.0.1:4000)" | `ai_runtime_rex/cli/launch.py` (`doctor_lines`, `KIKO_HINT` ~line 33) | ok |
| 8 | "kikolib==0.3.1 pinned, checksum-pinned wheel in `build/kikolib-wheel/`, later runs offline, offline machine can fetch by hand; `pip install` takes `kikolib>=0.3.1,<0.4`" | `scripts/kikolib_wheel.py:30-32,33`, `pyproject.toml:6`, `README.md:92-98` | ok |
| 9 | "Docker guard image: `docker build -t ai-rex-guard:latest .`" | `Dockerfile` (root), `docker-compose.yml:5-6`, `ai_runtime_rex/core/guard/__init__.py:26` | ok |
| 10 | "Windows: local tools run through Git Bash (`bash -c`), never cmd.exe" | `docs/USAGE.md:19-21`, `ai_runtime_rex/core/tools/bash.py:33-38,83,238,308` | ok (nuance: `auto` may fall back to PowerShell/cmd) |
| 11 | "Not done yet: `--allow` / `--deny` rule shortcuts (use `--config` with permission rules for now)" | `docs/AI-REX.md:460-461`; `runtime/cli_args.py:108-111` (`--allow-buffer`, `--allow-buffer-list`, `--mcp-allow` exist; no `--allow`/`--deny`) | false |
| 12 | "ACP permission questions are answered `deny`" | `ai_runtime_rex/core/acp/server.py:420-424`, `docs/PROTOCOLS.md` | ok |
| 13 | "Sessions: `--session`, `--continue`, one-shot" | `runtime/cli_args.py:70-73` | ok |
| 14 | "Docker guard network off by default; `GUARD_ALLOWED_DOMAINS` limits `net.fetch` only, not `bash`" | `ai_runtime_rex/core/guard/__init__.py:82-84`, `docs/guard-docker.md:82-84` | ok |
| 15 | "Every install carries the pinned kikolib wheel; `build/` is git-ignored; installers unpack the wheel" | `.gitignore:1-11`, `scripts/kikolib_wheel.py:8-9,33` | ok |
| 16 | "Testing: `pytest==9.0.2`; python suite about 700 tests" | `TESTING.md:23`, `TESTING.md:81`, `pyproject.toml:12` (`dev = ["pytest", ...]`) | stale/false |

## Packaging

Single version source (`ai_runtime_rex/__init__.py` `__version__ = "0.4.0"`, `pyproject.toml:9-11` dynamic,
`packaging/app.toml:8-10` `version_file = "ai_runtime_rex/__init__.py"`); explicit package list
(`pyproject.toml` `[tool.setuptools]`); `runtime` ships as a namespace package; rexlib mapped to `rexlib/rexlib`.
Installer unpacks the pinned kikolib wheel; deb / Windows zip via `packaging/`. `.gitignore` covers `__pycache__/`,
`build/`, `*.egg-info/`. Untracked `rex.config` and `uv.lock` exist at HEAD (owner state, not mine).

## Suggested improvements (prioritised, max 10)

1. **High — docs:** add the missing documents to `docs/INDEX.md` (e.g. `docs/design/2026-12-01-guard-copy-mode.md`,
   `docs/reviews/`, `docs/bg/`, `docs/research/`).
2. **High — docs:** update the README "`Not done`" list (`README.md:33`) and `docs/AI-REX.md` "Not done yet"
   (`docs/AI-REX.md:458-461`): the `task` tool now lives in `ai_runtime_rex.extras.orchestrator` (cleanup step 13);
   `--allow`/`--deny` rule shortcuts do not exist (`runtime/cli_args.py:108-111`).
3. **High — testing:** align the pytest pin (`TESTING.md:23`) with `pyproject.toml:12` (pin `pytest==9.0.2` in dev
   dependencies too) or vice versa.
4. **High — code:** split `ai_runtime_rex/core/permissions/bash_parse.py` (805 lines) and `ai_runtime_rex/core/tools/bash.py`
   (602) into focused modules (parser / shell / runner).
5. **Medium — architecture:** decide the fate of the second CLI surface (`rexlib.cli` for `rex rt` vs `runtime` for
   `ai-rex`); the two option objects (`rexlib.cli.CliOptions` vs `runtime` options) duplicate policy plumbing.
6. **Medium — security:** make the `git push` deny scan consistent (apply the same structured check in guard mode or
   document the boundary); the regex is best effort by design.
7. **Medium — quality:** shrink the mypy `ignore_errors` override list (`pyproject.toml` `[tool.mypy]`).
8. **Medium — docs:** refresh `docs/INDEX.md` status stamps (last updated 2026-11-29) and `RELEASE.md` version-source
   note (single source is now `ai_runtime_rex/__init__.py`, not only pyproject + runtimelib).
9. **Low — packaging:** `packaging/app.toml` payload lists are long and explicit; keep the layout tests
   (`tests/test_rexlib_import_layouts.py`, `tests/test_root_wheel.py`) as the guard.
10. **Low — testing:** refresh `test-results.txt` / record a fresh run after HEAD.

## What I could not verify

- Any test execution (skipped by instruction); native C++ suite (no compiler here); live model calls (forbidden);
  real installer runs; git-history secret scan (`git log -p -S"api_key"`) not performed; detailed behaviour of
  `docs/CONNECTING_MODELS.md`, `docs/AGENT-PROFILES.md`, `docs/CODE-STANDARDS.md`, `docs/design/*` claims beyond those
  cited; whether `rex doctor`'s backend probe handles every error path as documented.

## Cross-check with earlier reviewers

Both earlier reviews were read only after this draft was saved, per the procedure. Their base commit was `2ca491b`
(Big Pickle) / `2ca491b` (DeepSeek); this draft is of `0cb1b50` (code identical to `2ca491b`, docs delta only), so the
`file:line` cites below were re-checked against the current tree where the line numbers had shifted.

### Findings from `docs/BIG_PICKLE_REVIEW.md` — status against the current code

| Finding | Re-check against code at HEAD | Status |
|---|---|---|
| R1 — `Agent.stream` worker leak | `ai_runtime_rex/api.py` `stream` delegates via `for ev in self._session.stream(text)` with no inner-generator close; the delegating `Agent.stream` is itself a generator, so `close()`/`break` unwinds only the outer frame | **Confirm** |
| R2 — `path_fits_choice` misclassifies a Windows path on a POSIX host | `ai_runtime_rex/core/tools/bash_util.py:77-87` (`name = os.path.basename(path).lower()`; POSIX `basename` does not split `\`, so `C:\...\powershell.exe` passes the `bash` check) | **Confirm** |
| R3 — `is_loopback` does not unwrap IPv4-mapped IPv6 | `rexlib/rexlib/providers/transport.py:26-33` (`ipaddress.ip_address(host).is_loopback` only) | **Confirm** (fails closed — safe, only a false negative) |
| R4 — flaky test relies on `iterdir()` order | `tests/test_guard_copysync.py:147` (`assert [p.name for p in ws.iterdir()] == ["a.txt", ...]`) | **Confirm** (test-only defect) |
| D1 — two prompts, two configs, two models | `ai_runtime_rex/rt/parts.py` + `ai_runtime_rex/rt/gateway.toml:9-10` (default class `sonnet`) vs the `ai-rex` path reading `rex.config` | **Confirm** (config split; the `ai-rex` default-model value itself is not re-derivable from tracked files alone) |
| D2 — guard auto-applies writes without per-file approval | `docs/guard-docker.md` ("What is NOT protected", copy-mode design) | **Confirm** (documentation-side; the manual-run claim was not re-executed) |
| D3 — local file tools reject absolute paths | `ai_runtime_rex/core/tools/fileops.py` (`absolute paths are not allowed`) | **Confirm** |
| D4 — `docs/design/STATUS.md` drift | `docs/design/STATUS.md` marks sub-agent stages `-`; `ai_runtime_rex/extras/orchestrator/taskspawn.py:52` exists | **Confirm** |
| D5 — installer checks image existence, not compatibility | `scripts/install_check.py:87-106` (only `image inspect` + old-image fallback) | **Confirm** |
| D6 — review filename convention | n/a for this cross-check | n/a |

### Findings from `docs/DEEPSEEK_REVIEW.md` — status against the current code

| Finding | Re-check against code at HEAD | Status |
|---|---|---|
| DOC1 — "stdlib only" false (`py-vision-free`) | `pyproject.toml:9`, `ai_runtime_rex/cli/app.py:14-17`, `scripts/install_ai_rex.py:105`, `packaging/build-deb.sh:35-36` | **Confirm** (independently re-verified before reading DeepSeek's review; we agree) |
| Q1 — dead `core/security` package | Only tests import `PromptSanitizer` / `InputValidator` / `StructuredPromptBuilder`; no production module outside `ai_runtime_rex/core/security/` does | **Confirm** |
| Q2 — very large modules | `bash_parse.py` 805, `core/tools/bash.py` 602, `core/acp/server.py` 597, `core/mcp/__init__.py` 578 | **Confirm** |
| A1 — advertised aliases not shipped | Top-level `orchestrator/` and `rex_runtime_lib/` are absent from the explicit package list (`pyproject.toml:31-43`); nuance: `ai_runtime_rex.extras.orchestrator` **is** shipped | **Confirm** (with that nuance) |
| P3 / T2 — stale tracked `test-results.txt` | `test-results.txt:1-3` names commit `7990882`, not the reviewed commits | **Confirm** |
| T1 — doc-link test narrower than the index claims | `tests/test_doc_links.py:22-25` checks only `docs/`, `docs/design`, `docs/plans`, `docs/architecture` top level (no `rglob`) | **Confirm** |
| DOC3 — JSONL bridge "used by" external UIs | No such front-end sources in the tracked tree (designs / TODOs only) | **Confirm** |
| DOC4 — `TESTING.md:105` packaging layout | `TESTING.md` §8 vs `packaging/build-deb.sh:27-38` | **Confirm** |

### Findings both earlier reviewers missed (independently derived here)

1. `docs/INDEX.md` does not list several documents that exist in the tree
   (`docs/design/2026-12-01-guard-copy-mode.md`, `docs/reviews/*`, `docs/bg/REX-USER-GUIDE.bg.md`,
   `docs/research/2026-11-29-model-routing-and-cost.md`). Both earlier reviewers described the index as current.
2. The README "Not done or only partial" list predates cleanup step 13: the `task` tool now lives in
   `ai_runtime_rex.extras.orchestrator` (`ai_runtime_rex/core/tools/__init__.py:9-11`). Treated as "partial" by
   DeepSeek and not re-checked by Big Pickle; I found it stale.
3. `docs/AI-REX.md:460-461` lists `--allow` / `--deny` rule shortcuts as "not done yet"; no such flags exist
   (`runtime/cli_args.py:108-111` — real flags: `--allow-buffer`, `--allow-buffer-list`, `--mcp-allow`). Missed by both.
4. Security blind spot: `GUARD_ALLOWED_DOMAINS` limits only `net.fetch`, not `bash`
   (`docs/guard-docker.md:82-84`; default `--network none` at `ai_runtime_rex/core/guard/__init__.py:82-84`). Both
   earlier reviews described the network story but did not flag the `bash` half.

### Where the earlier reviews were wrong about the code

- DeepSeek's "the JSONL bridge is used by the C++ TUI, the Qt GUI and the web front-end" is **false** for the current
  tree — no such front-end sources are tracked here (designs / TODOs only). Big Pickle did not address it either.
- DeepSeek's packaging summary was partly muddled: `ai_runtime_rex.extras.orchestrator` **is** in the explicit package
  list (`pyproject.toml`), so the alias gap concerns the top-level names `orchestrator/` and `rex_runtime_lib/`, not
  the orchestrator feature itself.

### Disagreements worth recording

- **Docs:** Big Pickle 8 / DeepSeek 7 / Flint 5. Both earlier reviewers graded docs generously (≥7) despite index drift,
  the false `--allow`/`--deny` claim and the false dependency claim. Flint's independent score of 5 rests largely on
  findings both earlier reviews under-reported or re-interpreted.
- **Security:** Big Pickle 8 / DeepSeek 9 / Flint 7. DeepSeek's 9 includes the now-confirmed dead `security` package and
  the R2 bash-selector edge (now confirmed) strengthens the security chapter of this draft.
- **Overall:** Big Pickle 7.5 / DeepSeek 8 / Flint 6. After the cross-check, the Flint draft's lower overall is best
  explained by the documentation cluster and by not having executed the suite, rather than by a misreading; the
  earlier reviewers' higher scores rest heavily on their own runs (Big Pickle) or on self-confirmed findings
  (DeepSeek).


## Scores 1-10

| Area | Score |
|---|---|
| Structure | 5 |
| Quality | 5 |
| Architecture | 6 |
| Testing | 6 |
| Security | 7 |
| Docs | 5 |
| Packaging | 7 |
| Overall | 6 |

## Bottom line

The core engineering (guard isolation, compaction, embed facade, `rex rt` wiring) is in good shape and its safety
defaults are verifiably strong. The main risks are documentation drift and the still-present dual CLI/library surface;
test evidence is stale and could not be refreshed in this session.
