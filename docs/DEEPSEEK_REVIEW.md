# Independent code review: rex (`refactor/ai-runtime-rex`)

- **Date:** 2026-12-03
- **Branch:** `refactor/ai-runtime-rex`
- **Commit:** `2ca491b522a85c77e751591529c611f5a781467a`
- **OS:** Linux 7.0.0-44-generic x86_64 (`peterk-ThinkPad-L430`)
- **Python:** 3.12.3
- **Model:** DeepSeek V4.1 Flash Free
- **Tool:** opencode
- **Scope:** read-only review of the tracked tree (577 files). Per the owner's instruction, `docs/REVIEW-PROCEDURE.md` step 5 (**Run the tests**) was skipped completely; no test command, model call, install, network request, or git state change was made.

The tree was already dirty before the review: no tracked files modified, but three untracked paths existed — `docs/BIG_PICKLE_REVIEW.md`, `rex.config`, `uv.lock`. I did not read `rex.config` (it may hold credentials) and did not read the other review until this independent draft was saved.

---

## Summary and verdict

This is a carefully engineered codebase with unusually strong safety work around the Docker guard, copy-mode sync, shell environment scrubbing, and SSRF-resistant web fetch. The architecture is deliberate: `ai_runtime_rex.core` is the engine, `runtime/` and `rexlib/` are apps/libraries, and `extras/` is explicitly optional. The main weaknesses are documentation drift (a repeated "standard library plus kikolib" claim that is no longer true), a shipped-but-unused `core/security` package that implies protection it does not provide, and a packaging gap where two advertised compatibility aliases are absent from the wheel and installers. I could not execute the suite, so all test conclusions are from reading code and configuration, not from a current run.

---

## 1. Structure

**Layout (verified from the tracked tree).**

| Area | Purpose | Key paths |
|---|---|---|
| Engine | Agent loop, LLM clients, tools, permissions, guard, MCP, ACP | `ai_runtime_rex/core/` |
| CLI app | `ai-rex` command, flags, REPL, one-shot, bridges | `runtime/` |
| Library | `rexlib` prompt/runtime (used by bare `rex rt`) | `rexlib/rexlib/` |
| Optional layers | Orchestrator, legacy `REX`, old permission policy | `ai_runtime_rex/extras/` |
| Guard container | Code that runs inside the Docker image | `guard/`, `Dockerfile` |
| Compatibility | Deprecated import aliases for one release | `ai_runtime_rex/_shim.py`, `runtimelib/`, `orchestrator/`, `rex_runtime_lib/` |
| Docs/tests | Procedure, design, runbooks, 182 test files | `docs/`, `tests/` |

**Strengths**

- Clear separation of engine, app, library, and extras. The engine does not import `extras` (`ai_runtime_rex/__init__.py:10-11`; `ai_runtime_rex/core/tools/__init__.py:9-10`).
- Compatibility shims are centralized in one table (`ai_runtime_rex/_shim.py:26-40`) instead of scattered re-export modules.
- Explicit package list in `pyproject.toml:31-43` avoids setuptools discovery surprises, with a wheel test to enforce it (`tests/test_root_wheel.py:9-18`).
- Single version source is real (`ai_runtime_rex/__init__.py:17`; `pyproject.toml:3-4,22-23`).

**Concerns**

- **Shipped dead security package.** `ai_runtime_rex/core/security/` is re-exported by `ai_runtime_rex/core/security/__init__.py:7-11` and exercised by tests (`tests/test_security.py:9`, `tests/test_sanitizer_zero_width.py:9`), but no production module imports `PromptSanitizer`, `InputValidator`, or `StructuredPromptBuilder`. It is still shipped because the package is listed in `pyproject.toml:36`. See finding **Q1**.
- **Large modules.** `ai_runtime_rex/core/permissions/bash_parse.py` (805 lines), `ai_runtime_rex/core/tools/bash.py` (602), `ai_runtime_rex/core/acp/server.py` (597), and `ai_runtime_rex/core/mcp/__init__.py` (578) are the biggest engine files. They are documented as split-out modules, so this is a maintenance concern, not a defect. See finding **Q2**.
- **A stale tracked test artifact.** `test-results.txt` is tracked at the repo root and still names commit `7990882`, Windows 11, and Python 3.14.7 (`test-results.txt:1-3`), while this review is of `2ca491b`. See finding **P3**.

---

## 2. Code quality

**Strengths**

- Error messages are concrete and actionable, for example the removed mount mode tells the user exactly what changed (`ai_runtime_rex/core/guard/copyclient.py:38-43`).
- Path safety is layered: `resolve_in_workspace` rejects absolute paths, `~`, NUL bytes, and escapes (`ai_runtime_rex/core/tools/fileops.py:420-431`); permission matching also checks the resolved real path to defeat symlinks (`ai_runtime_rex/core/permissions/real_paths.py:5-8,16-28`).
- The edit tool's read-before-edit hash check is shared by both the dedicated `edit` tool and `fileops edit` (`ai_runtime_rex/core/tools/edit.py:64-65,96-110`).
- Guard command construction is explicit and hardened (`ai_runtime_rex/core/guard/__init__.py:112-132`).
- Comments mostly explain invariants and past bugs rather than restating code, which is useful in a security-sensitive codebase.

**Weaknesses**

- **Q1 — Dead "defense-in-depth" security module.** `ai_runtime_rex/core/security/sanitizer.py:8` promises "Defense-in-depth against prompt injection", but the only production imports are re-exports in `ai_runtime_rex/core/security/__init__.py:11`. A grep over `ai_runtime_rex/`, `runtime/`, and `rexlib/` finds no use outside `core/security/` and tests. The real protections are elsewhere (untrusted-result tagging in `ai_runtime_rex/core/agent/tool_calls.py:143`, path/permission checks, guard boundaries). **Fix:** either wire `InputValidator` into the places where user and tool text enter the prompt, or delete the package and its tests and remove it from `pyproject.toml:36`. Do not keep a security module that creates a false impression of coverage.
- **Q2 — Very large parser/executor modules.** `ai_runtime_rex/core/permissions/bash_parse.py` is 805 lines and `ai_runtime_rex/core/tools/bash.py` is 602. The permission parser and the executor change for different reasons; splitting them (parse tokens / classify risk / execute) would make the deny logic easier to test exhaustively. **Fix:** extract the shell-parse and risk-classification stages into separate modules with table-driven tests; leave process launch and timeout handling in `bash.py`.
- **Q3 — A docstring claims a boundary that is intentionally soft.** `ai_runtime_rex/core/permissions/rules.py:47` and the module docs describe the bash deny as best effort, and `docs/guard-docker.md:47-59` lists what is not protected. This is honest and good; the only improvement is to keep the warning close to the CLI help text as well.

---

## 3. Architecture

**Strengths**

- The engine/app/library split is real and enforced by import direction, not only by folder names (`ai_runtime_rex/__init__.py:10-11`).
- The guard is a separate process with a narrow JSON protocol (`ai_runtime_rex/core/guard/__init__.py:160-178`), and copy mode keeps the host folder out of the container entirely (`ai_runtime_rex/core/guard/copyclient.py:10-12`).
- Permission precedence is explicit and documented: deny > ask > allow > allow buffer > mode default (`ai_runtime_rex/core/permissions/rules.py:19,378`).
- Configuration has one schema/default source per area (`ai_runtime_rex/core/config/guardfields.py:22-40`), and the guard reads the same names the docs show.
- The `rex rt` path is deliberately separate and documented as local-only (`ai_runtime_rex/rt/parts.py:10-13,32-33`; `ai_runtime_rex/rt/__main__.py:16-30`).

**Concerns**

- **A1 — Compatibility aliases are promised beyond what is shipped.** `ai_runtime_rex/__init__.py:10-11` and `README.md:149-150` describe `runtimelib`, `rex_runtime_lib`, and `orchestrator` as one-release aliases, but `pyproject.toml:31-43`, `scripts/install_ai_rex.py:50`, and `packaging/build-deb.sh:27-38` ship only `ai_runtime_rex`, `runtime`, `runtimelib`, and `rexlib`. `orchestrator/` and `rex_runtime_lib/` exist in the checkout and work there, but an installed wheel/deb/zip user gets `ImportError`, not a deprecation warning. See finding **P1**.
- **A2 — The security package is an architectural island.** See **Q1**. It looks like a layer but is not connected to the prompt path.
- **A3 — The wheel intentionally omits aliases, but the test only checks the shipped roots.** `tests/test_root_wheel.py:27-28` restricts `ROOTS` to `ai_runtime_rex`, `runtime`, `runtimelib`, and `rexlib/rexlib`, so the omission of `orchestrator/` and `rex_runtime_lib/` is invisible to the wheel test.

---

## 4. Testing

**Command and counts**

- Per the owner's instruction and `docs/REVIEW-PROCEDURE.md` step 5, **no tests were run**. There is no pass/fail/skip count for commit `2ca491b` in this report.
- Inventory from the tracked tree: 182 `tests/*.py` files, 73,615 total Python lines, 4 `pytest.mark.live` tests in `tests/test_websearch.py:271-310`, 74 `skip`/`skipif` occurrences, and 26 test files that use `mock`/`patch`.
- `pyproject.toml:65-66` defines the `live` marker and deselects it by default with `addopts = "-m 'not live'"`, so the normal suite is offline by design.
- The tracked `test-results.txt:6-13` reports 743 passed, 0 failed, 37 skipped at commit `7990882` (2026-11-25, Windows 11, Python 3.14.7). That is **not** evidence for this commit.

**Quality from reading**

- Good coverage of the risky areas: permission rules (`tests/test_permission_rules.py`, `tests/test_permission_rules_characterisation.py`), guard copy mode (`tests/test_guard_copyclient.py`, `tests/test_guard_recovery.py`), no-Docker safety (`tests/test_local_safety.py`), and the JSONL bridge (`tests/test_jsonl_bridge.py`).
- The safety tests explicitly assert no-network/no-key invariants (`tests/test_local_safety.py:1-10`).
- `tests/test_root_wheel.py` is a strong idea: it builds the wheel and fails if a tracked package file is missing (`tests/test_root_wheel.py:9-18,73-84`).

**Concerns**

- **T1 — The doc-link test is narrower than the index claims.** `docs/INDEX.md:3-4` says `tests/test_doc_links.py` checks every link and every document named there. The test only scans `README.md`, `AGENTS.md`, `RELEASE.md`, `TESTING.md`, plus the top level of `docs/`, `docs/design`, `docs/plans`, and `docs/architecture` (`tests/test_doc_links.py:22-25`). Nested folders such as `docs/testing/`, `docs/websearch/`, and `docs/history/` are not checked. **Fix:** use `rglob("*.md")` over `docs/` excluding `docs/history/` and review records, and extend `INDEX_DOCS` if needed.
- **T2 — The tracked result file is stale.** See **P3**. It can mislead a reader into thinking the current commit passed.

---

## 5. Security

**Strengths (verified in code)**

- **Container hardening:** `ai_runtime_rex/core/guard/__init__.py:112-132` builds `docker run` with `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges=true`, `--pids-limit`, `--memory`, `--cpus`, a non-root `--user 1000:1000`, private `/tmp` and `/var/tmp` tmpfs, and no `--network` unless configured. The comment at lines 135-136 explains why host config and the API key are not mounted.
- **Copy-mode change validation:** the host checks every name and target before writing (`ai_runtime_rex/core/guard/copyapply.py:10-12,69,80,85-106`), `.git` spellings are skipped (`ai_runtime_rex/core/guard/copyin.py:11,147`), and symlinks and case-only renames are refused (`docs/guard-docker.md:58-59`).
- **SSRF-resistant web fetch:** only global addresses are allowed, IPv4-mapped/NAT64 addresses are judged by their embedded IPv4, DNS is resolved once and pinned, proxies are deliberately ignored, redirects are re-checked, and the body is capped at 2 MiB (`ai_runtime_rex/core/tools/webfetch.py:12-20,40-42,52-79,237,262-263,284-296`).
- **Environment scrubbing:** credential-like variables are removed before local commands run (`ai_runtime_rex/core/tools/bash_util.py:41-57`), and the bash tool uses `shell=False` with an explicit argv (`ai_runtime_rex/core/tools/bash.py:510`).
- **Read-before-edit and symlink-aware permissions:** `ai_runtime_rex/core/tools/edit.py:64-65,96-110`; `ai_runtime_rex/core/permissions/real_paths.py:5-8,16-28`.
- **Honest threat model:** `docs/guard-docker.md:47-59` lists network exfiltration, secrets in the copy, code the user runs, approval fatigue, and symlinks. This is exactly the kind of documentation a security-minded review wants to see.

**Concerns**

- **S1 — The unused sanitizer package.** See **Q1**. It is a quality/documentation problem more than an exploitable bug, but in a security-sensitive repo a module named `security` that is not on the prompt path is a trap for future maintainers.
- **S2 — Bash deny is best effort.** The parser can be evaded by shell features; the module says so (`ai_runtime_rex/core/permissions/rules.py:47` and the module docstring), and `docs/guard-docker.md:47-51` explains that the guard, not the deny list, is the boundary. Keep this wording; do not let the CLI describe the deny list as a sandbox.
- **S3 — No live secrets found.** `git log -p -S'api_key'` only matched dummy fixtures such as `sk-abcdefghijklmnopqrstuvwxyz0123` in tests. I did not print or read the untracked `rex.config`.

---

## 6. Documentation

**Strengths**

- The docs are unusually complete: CLI reference (`docs/AI-REX.md`), protocol wire format (`docs/PROTOCOLS.md`), guard threat model (`docs/guard-docker.md`), packaging (`RELEASE.md`, `TESTING.md`), and a maintained index (`docs/INDEX.md`).
- The "not done or only partial" list in `README.md:33-36` is honest.
- The guard doc's "What is NOT protected" section (`docs/guard-docker.md:47-59`) is a model for security documentation.
- The documentation index is checked by a test, and the main links resolve (`tests/test_doc_links.py`).

**Concerns**

- **DOC1 — The "standard library only" story is false.** `README.md:10`, `README.md:92`, `README.md:163`, and `pyproject.toml:5` all say the runtime is stdlib-only plus `kikolib`, but `pyproject.toml:9` declares `py-vision-free>=1.0.1,<2`, and `ai_runtime_rex/cli/app.py:14-17` imports it at module top level. The installers and the deb also unpack `py_vision_free` (`scripts/install_ai_rex.py:105`; `packaging/build-deb.sh:35-36`). See **DOC2**.
- **DOC2 — The dependency claim is repeated in four places.** Fixing one is not enough; use one wording ("stdlib + kikolib; the optional `rex cli` TUI also needs py-vision-free") and repeat it consistently.
- **DOC3 — The JSONL bridge is described as already used by three external UIs.** `README.md:29` and `docs/AI-REX.md:215` say the C++ TUI, Qt GUI, and web front-end use it. The bridge itself is real (`runtime/cli_args.py:84`), but none of those applications ship in this repo; only designs/tasks exist (`docs/design/2026-11-28-rex-tui.md`, `docs/TODO-WEB-UI.md`). Change "used by" to "intended for" or name the one real consumer.
- **DOC4 — `TESTING.md:105` describes an older packaging layout.** It says the builds copy only `runtime/`, `runtimelib/`, and `vendor/kikolib`; the actual deb copies `runtime`, `runtimelib`, `ai_runtime_rex`, and `rexlib/rexlib`, and unpacks both `kikolib` and `py_vision_free` (`packaging/build-deb.sh:27-38`).

---

## 7. Docs vs code

| Claim | Evidence | Status |
|---|---|---|
| "Python standard library only (plus `kikolib`)" (`README.md:10`) | `pyproject.toml:9` adds `py-vision-free`; `ai_runtime_rex/cli/app.py:14-17` imports it | **false** |
| "`kikolib` (the one library ai-rex needs besides the standard library)" (`README.md:92`) | Same as above; `scripts/install_ai_rex.py:105` and `packaging/build-deb.sh:35-36` also unpack `py_vision_free` | **false** |
| "Production code uses the standard library and kikolib only" (`README.md:163`) | Same as above | **false** |
| "Small stdlib-only agent runtime" (`pyproject.toml:5`) | Same as above | **false** |
| JSONL bridge "used by the C++ TUI, the Qt GUI, the web front-end" (`README.md:29`) | Bridge exists (`runtime/cli_args.py:84`); no such apps in the tracked tree, only `docs/design/2026-11-28-rex-tui.md` and `docs/TODO-WEB-UI.md` | **stale** |
| Sub-agent spawning and orchestrator are "not done or only partial" (`README.md:33`) | `ai_runtime_rex/extras/orchestrator/taskspawn.py:52` implements `TaskSpawnTool`; `taskspawn.py:8-11` says only the orchestrator registers it; `ai_runtime_rex/core/tools/__init__.py:9-10` keeps it out of the engine default set | **ok** (honest "partial") |
| `rex doctor` checks terminal, display, py-vision-free, `rex.config`, backend (`README.md:71-73`) | `ai_runtime_rex/cli/launch.py:167-186` | **ok** |
| Guard image is `ai-rex-guard:latest` (`README.md:106`) | `ai_runtime_rex/core/config/guardfields.py:23`; `ai_runtime_rex/core/guard/__init__.py:90-94`; `Dockerfile:6-47` | **ok** |
| `--local-tools` runs tools on the host behind the gate (`README.md:109`) | `runtime/cli_args.py:113` defines `--unsafe-local-tools` with `--local-tools` as an alias | **ok** |
| `ai-rex --base-url ... -m sonnet` (`README.md:118`) | `runtime/cli_args.py:54` (`--base-url`), `runtime/cli_args.py:46` (`-m`) | **ok** |
| REPL commands `/help /model /models /context /reset /allow /doctor /exit` (`README.md:121-122`) | `runtime/repl_commands.py:463-480,488`; `runtime/commands.py:23-27` | **ok** |
| One version source in `ai_runtime_rex/__init__.py` (`README.md:142`) | `ai_runtime_rex/__init__.py:17`; `pyproject.toml:3-4,22-23` | **ok** |
| Tests need "no network, no Docker" (`README.md:156`) | `pyproject.toml:65-66` deselects `live`; live tests exist in `tests/test_websearch.py:271-310`; Docker paths are not executed in this review | **ok** (network part confirmed; Docker part not run) |
| `python -I tools/check_ai_header.py` fails on a missing attribution line (`README.md:173`) | `tools/check_ai_header.py:1-40` | **ok** |
| `ai-rex` "never writes a config file" (`docs/AI-REX.md:11`) | `ai_runtime_rex/core/config/sources.py:32-36` makes `FileSource.save` raise; `sources.py:58-66` `EnvSource.save` is never called; only the installer writes `rex.config` (`scripts/install_ai_rex.py:72-85`) | **ok** |
| State paths under `state/` or `~/.config/ai-rex` (`docs/AI-REX.md:73-77`) | `runtime/__main__.py:270`; `ai_runtime_rex/core/session/__init__.py:332`; `ai_runtime_rex/core/permissions/allow_buffer.py` | **ok** |
| `--ui-jsonl` is an alias of `--jsonl` (`docs/PROTOCOLS.md:75`) | `runtime/cli_args.py:84` | **ok** |
| `allow_always` is also stored as a per-workspace allow rule (`docs/PROTOCOLS.md:64`) | `ai_runtime_rex/core/agent/gate.py:291` calls `add_allow_always`; `ai_runtime_rex/core/permissions/rules.py:491-510` persists it | **ok** |
| `docker_guard.mode = mount` was removed and is refused (`docs/guard-docker.md:12`) | `ai_runtime_rex/core/guard/copyclient.py:35-44` raises a `ValueError` naming the change | **ok** |
| `.git` is never copied into the guard (`docs/guard-docker.md:10,17`) | `ai_runtime_rex/core/guard/copyin.py:11,147` | **ok** |
| Copy limits: 50000 files, 1 GiB, 120 s (`docs/guard-docker.md:36-37`) | `ai_runtime_rex/core/guard/copyin.py:43-45`; `ai_runtime_rex/core/config/guardfields.py:39-41` | **ok** |
| Files above 4 MiB are held (`docs/guard-docker.md:24`) | `ai_runtime_rex/core/guard/copyin.py:46` (`sync_max_file_bytes = 4 << 20`) | **ok** |
| Guard is read-only root, no capabilities, network off by default (`README.md:25`) | `ai_runtime_rex/core/guard/__init__.py:112-132` | **ok** |
| Packaging copies only `runtime/`, `runtimelib/`, `vendor/kikolib` (`TESTING.md:105`) | `packaging/build-deb.sh:27-38` also copies `ai_runtime_rex` and `rexlib/rexlib`, and unpacks `py_vision_free` | **stale** |
| `tests/test_doc_links.py` checks every link/document (`docs/INDEX.md:3-4`) | Test scans only selected roots/top-level folders (`tests/test_doc_links.py:22-25`); nested docs are not covered | **ok** (partial coverage) |

---

## 8. Packaging

**Strengths**

- Single version source is wired correctly (`ai_runtime_rex/__init__.py:17`; `pyproject.toml:3-4,22-23`).
- Explicit package list avoids setuptools discovery problems (`pyproject.toml:30-43`).
- `tests/test_root_wheel.py` builds the wheel and fails on a missing package file (`tests/test_root_wheel.py:9-18,73-84`).
- `.gitignore` covers caches, build output, wheels, and native libraries (`/.gitignore:1-19`); no tracked `.pyc` files.
- Installers set executable mode on wrappers (`scripts/install_ai_rex.py:114,189`) and create `rex.config` only when missing (`scripts/install_ai_rex.py:72-85`).

**Concerns**

- **P1 — Advertised compatibility aliases are not shipped.** `README.md:149-150` and `ai_runtime_rex/__init__.py:10-11` promise `orchestrator`, `runtimelib`, and `rex_runtime_lib` as deprecated aliases; `pyproject.toml:31-43` and `scripts/install_ai_rex.py:50` ship `runtimelib` but not the other two. **Fix:** add `orchestrator` and `rex_runtime_lib` to `[tool.setuptools] packages` and to `PACKAGES` (or deliberately narrow the promise to "checkout only"). Add a wheel test that imports each alias.
- **P2 — The "stdlib-only" wheel narrative does not mention `py-vision-free`.** See **DOC1**. The wheel is not stdlib-only; the dependency is declared at `pyproject.toml:9` and imported by `ai_runtime_rex/cli/app.py:14-17`.
- **P3 — `test-results.txt` is tracked and stale.** `test-results.txt:1-3` names commit `7990882` and Windows Python 3.14.7; the current commit is `2ca491b`. **Fix:** `git rm --cached test-results.txt`, add it to `.gitignore`, and keep it only as a CI artifact (as `TESTING.md:100-101` already does).
- **P4 — `runtime/` is a namespace package listed explicitly.** `pyproject.toml:30` says "runtime has no `__init__.py` (namespace package); listing it here still ships it." The wheel test covers this, but I could not run it. If a future setuptools version tightens explicit-package handling, the CLI could silently disappear from the wheel. Consider adding `runtime/__init__.py` or a build-time assertion. This is a watch item, not a confirmed bug.

---

## 9. Suggested improvements (prioritised, max 10)

1. **Fix the dependency story.** Change `README.md:10`, `README.md:92`, `README.md:163`, and `pyproject.toml:5` to name `py-vision-free`, or move `py-vision-free` to an optional extra (for example `ai-rex[tui]`) and make the `rex cli` import lazy.
2. **Ship or de-promise the aliases.** Add `orchestrator` and `rex_runtime_lib` to `pyproject.toml` packages and `scripts/install_ai_rex.py:50`, or remove them from the compatibility promise in `README.md:149-150` and `ai_runtime_rex/__init__.py:10-11`.
3. **Remove or wire the dead `core/security` package.** Either integrate `InputValidator` into the prompt path or delete `ai_runtime_rex/core/security/`, its tests, and its `pyproject.toml:36` entry.
4. **Update the packaging description.** Rewrite `TESTING.md:105` to match `packaging/build-deb.sh:27-38`.
5. **Correct the external-UI claim.** Change `README.md:29` and `docs/AI-REX.md:215` from "used by" to "intended for", or name a consumer that actually ships.
6. **Untrack `test-results.txt`.** Keep it as a CI artifact only (`TESTING.md:100-101`).
7. **Broaden the doc-link test.** Use `rglob("*.md")` over the maintained docs tree and exclude only `docs/history/` and review records (`tests/test_doc_links.py:22-25`).
8. **Split the bash parser/executor.** Reduce `ai_runtime_rex/core/permissions/bash_parse.py` (805 lines) and `ai_runtime_rex/core/tools/bash.py` (602) into parse, classify, and execute units with focused tests.
9. **Add an install-time import smoke test for every advertised alias.** In `tests/test_root_wheel.py`, import `runtimelib`, `orchestrator`, and `rex_runtime_lib` from the built wheel.
10. **Re-run the suite on this commit and record the result.** The owner should run `python tools/run_tests.py` (or `pytest -q`) in a venv and replace the stale `test-results.txt` with results for `2ca491b`.

---

## 10. What I could not verify

- **Test results for `2ca491b`.** Step 5 was skipped by instruction. The 743/0/37 numbers in `test-results.txt` belong to commit `7990882`, not this tree.
- **Wheel build and namespace-package shipping.** `tests/test_root_wheel.py` was not run; the claim that `runtime` (no `__init__.py`) ships correctly is read from the comment at `pyproject.toml:30` and the test source, not observed.
- **Docker guard behavior at runtime.** All guard conclusions are from code and docs; no container was built or started.
- **Model calls, tool-calling, streaming, and ACP behavior.** No network or model endpoint was used.
- **The untracked `rex.config`.** I did not read it because it may contain credentials. It is an untracked pre-existing file, not part of the reviewed commit.
- **The Big Pickle review.** Not read until after this draft was saved, per the procedure.

---

## 11. Scores (independent draft)

These are the scores from the blind draft. The cross-check in the final section revises Testing, Quality, Security, and the overall score after reading Big Pickle's run; the final scores are at the end of this report.

| Area | Score (1–10) | Reason |
|---|---:|---|
| Structure | 8 | Clear engine/app/library/extras split; a few very large modules and an island package. |
| Quality | 8 | Strong error handling and invariants; dead `security` package and some oversized files. |
| Architecture | 8 | Deliberate boundaries and a real guard process; alias packaging breaks the compatibility story. |
| Testing | 7 | Broad, well-targeted suites, but not run here; doc-link coverage is narrower than advertised. |
| Security | 9 | Excellent guard hardening, copy validation, SSRF defenses, and honest threat model; unused sanitizer is the blemish. |
| Docs | 7 | Extensive and candid, but the dependency claim is false in four places and one packaging section is stale. |
| Packaging | 7 | Single version source and a wheel test are strong; alias packages are missing and a stale artifact is tracked. |
| **Overall** | **8** | A mature, security-conscious codebase with documentation drift and a small packaging gap. |

---

## 12. Bottom line

This is a genuinely strong codebase, especially around the guard, copy-mode sync, and web-fetch safety; the authors clearly think about failure modes and document the limits honestly. The main work before release is to make the documentation match the code (the "stdlib-only" claim is no longer true) and to either ship or stop promising the `orchestrator` and `rex_runtime_lib` aliases. The unused `core/security` package should be removed or connected, because a security module that is not on the prompt path is worse than no module at all.

---

## Cross-check with Big Pickle

I read `docs/BIG_PICKLE_REVIEW.md` only after saving the independent draft above. Big Pickle ran the installed product and the full suite (`15 failed, 3902 passed, 54 skipped, 4 deselected` in 292.79 s), so its runtime observations are stronger evidence for behaviour than my static review. My review adds packaging and dependency findings it did not report, and its run adds real defects I missed.

### Their findings I re-checked in code

| Their finding | Evidence I re-read | Result |
|---|---|---|
| **R1** `Agent.stream` leaks the `rex-session` worker on early close | `ai_runtime_rex/api.py:74-84` delegates with `for ev in self._session.stream(text)` and has no `finally: inner.close()`; `GeneratorExit` closes only the outer generator | **Confirmed. I missed it.** This is the highest-value finding in either review for embedders. |
| **R2** `path_fits_choice` misclassifies a Windows path on a POSIX host | `ai_runtime_rex/core/tools/bash_util.py:80` uses `os.path.basename(path)`, which does not split `\` on Linux | **Confirmed. I missed it.** Narrow, but it is exactly the regression the test guards. |
| **R3** `is_loopback` does not unwrap IPv4-mapped IPv6 | `rexlib/rexlib/providers/transport.py:27-33` calls `ipaddress.ip_address(host).is_loopback` without checking `.ipv4_mapped` | **Confirmed. I missed it.** Fails closed (safe), but rejects a valid loopback endpoint. |
| **R4** flaky test depends on `iterdir()` order | `tests/test_guard_copysync.py:147` compares `[p.name for p in ws.iterdir()]` to a fixed list | **Confirmed. I missed it.** Test-only defect. |
| **D1** two prompts, two configs, two models | `ai_runtime_rex/rt/parts.py:39-49` reads `AI_REX_GATEWAY` / `<install>/gateway.toml` / built-in `gateway.toml`; `ai_runtime_rex/rt/__main__.py:18`; it never reads `rex.config`. The built-in default class is `sonnet` (`ai_runtime_rex/rt/gateway.toml:9-10`) | **Confirmed.** I noted the split as structure but did not call out the coherence defect. This is the most important architectural finding. |
| **D2** guard auto-applies ordinary workspace writes | `docs/guard-docker.md:21-27` says only the held list (hook files, large files) asks; ordinary writes sync. `ai_runtime_rex/core/guard/copyapply.py` validates names, not user intent | **Confirmed.** I treated copy-mode validation as a strength, which it is; the docs still need the explicit "ordinary edits land without per-file approval" sentence. |
| **D3** local file tools reject absolute paths and waste a round trip | `ai_runtime_rex/core/tools/fileops.py:426-427` raises `PermissionError`; the tool description does not warn the model to use workspace-relative paths | **Confirmed.** Security-positive, UX-negative; add the hint to the schema/description. |
| **D4** `docs/design/STATUS.md` drift | `docs/design/STATUS.md:10-29` marks the sub-agent/tool stages as `-` (not built), while `ai_runtime_rex/extras/orchestrator/taskspawn.py:52` and the orchestrator exist | **Confirmed. I missed it.** Status docs should not lag the tree. |
| **D5** installer checks that the guard image exists, not that it is compatible | `scripts/install_check.py:78-106` only runs `image inspect`; `guard/entrypoint.py:150` exposes `ws.changes` but there is no `ws.hello`/version handshake | **Confirmed. I missed it.** A stale image surfaced as `Method not found: ws.changes` on first sync. |
| **D6** review filename convention | Not applicable to this owner-requested `docs/DEEPSEEK_REVIEW.md` path | **No code issue.** |

### My findings Big Pickle did not report

- **Dependency understatement.** `README.md:10`, `README.md:92`, `README.md:163`, and `pyproject.toml:5` say stdlib + `kikolib`, but `pyproject.toml:9` declares `py-vision-free` and `ai_runtime_rex/cli/app.py:14-17` imports it. The installers also unpack `py_vision_free` (`scripts/install_ai_rex.py:105`; `packaging/build-deb.sh:35-36`).
- **Dead `core/security` package.** `ai_runtime_rex/core/security/sanitizer.py` and its re-exports are used only by tests; no production path imports `PromptSanitizer`/`InputValidator`. It is still shipped (`pyproject.toml:36`).
- **Alias packaging gap.** `README.md:149-150` and `ai_runtime_rex/__init__.py:10-11` promise `orchestrator` and `rex_runtime_lib` as one-release aliases, but `pyproject.toml:31-43`, `scripts/install_ai_rex.py:50`, and `packaging/build-deb.sh:27-38` do not ship them. They work from a checkout, not from an installed artifact.
- **Stale tracked `test-results.txt`.** `test-results.txt:1-3` names commit `7990882` and Windows Python 3.14.7; it is not evidence for `2ca491b`.
- **Stale packaging description in `TESTING.md:105`.** The deb also copies `ai_runtime_rex` and `rexlib/rexlib` and unpacks `py_vision_free` (`packaging/build-deb.sh:27-38`).
- **Aspirational external-UI claim.** `README.md:29` and `docs/AI-REX.md:215` say the JSONL bridge is "used by" a C++ TUI, Qt GUI, and web front-end; none of those apps ship in this tree.
- **Doc-link test coverage gap.** `tests/test_doc_links.py:22-25` scans only selected roots and the top level of four docs folders, not nested `docs/testing/`, `docs/websearch/`, or `docs/history/`.

### Where we differ

- **Scores.** Big Pickle gave `7.5` overall; my independent draft gave `8`. Their run confirms three real product defects (R1-R3) and a flaky test, so I revise my testing and quality scores downward to match the evidence. The structural, security-design, and packaging strengths both reviews agree on.
- **D2 framing.** I read copy-mode validation as a security strength; Big Pickle reads the absence of per-file approval for ordinary edits as a documentation gap. Both are true: the mechanism is sound, but "guard" reads stronger than it is. The guard doc's "What is NOT protected" section should absorb this point explicitly.
- **Absolute paths (D3).** I listed `resolve_in_workspace`'s rejection of absolute paths as a security positive; Big Pickle notes the model wastes a turn discovering it. The fix is documentation in the tool schema, not loosening the check.
- **Test counts.** I could not verify their `3902 passed / 15 failed / 54 skipped / 4 deselected` result; it is plausible and consistent with the failures they name, but this report did not run the suite.

### Revised scores after cross-check

| Area | Score (1–10) | Change from independent draft |
|---|---:|---|
| Structure | 8 | unchanged |
| Quality | 7 | down 1: R1-R3 are real small defects |
| Architecture | 8 | unchanged; D1 is a coherence problem, not a structural failure |
| Testing | 6 | down 1: 15 failures, including three product defects and a flaky test, plus hygiene failures |
| Security | 8 | down 1: R2/R3 are correctness issues with a security edge (both narrow; R3 fails closed) |
| Docs | 7 | unchanged |
| Packaging | 7 | unchanged |
| **Overall** | **7.5** | down 0.5: strong engineering, but not yet "one product" until R1-R4 and D1 are fixed |

### Final bottom line

This is a serious, well-engineered coding agent with a genuinely good guard and permission model; the documentation and packaging drift I found is fixable and does not undermine the core design. Big Pickle's run adds three real product defects (R1-R3) and a flaky test that should be fixed before release, and the two-config/two-model split (D1) is the main coherence gap. Fix R1-R4, align the docs with the code, ship or de-promise the compatibility aliases, and remove or wire the unused `security` package, and this is comfortably an 8+ codebase.
