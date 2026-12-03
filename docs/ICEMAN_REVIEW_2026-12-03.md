# Independent code review: rex (`refactor/ai-runtime-rex`)

- **Date:** 2026-12-03
- **Branch:** `refactor/ai-runtime-rex`
- **Commit reviewed:** `0cb1b50` (docs: independent reviews by Big Pickle and DeepSeek (2ca491b)); code identical to `2ca491b`, only docs were added in `0cb1b50`
- **OS:** Linux 6.8.0-106-generic x86_64
- **Python:** 3.12.3
- **Model:** Iceman Free (opencode/iceman-free)
- **Tool:** opencode
- **Scope:** Read-only review of tracked tree at `/home/peterk/rex` (579 tracked files). I did not run tests, install packages, make network calls, change git state, or modify project files other than creating this report.

Tree state before review: dirty with untracked `rex.config` and `uv.lock` (`git status --short`); I did not read `rex.config`.

## Summary and verdict

`ai-rex`/`rex` is a substantial Python codebase with a clear split between the engine (`ai_runtime_rex.core`), CLI/runtime (`runtime/`), rexlib library (`rexlib/`), and optional extras. The strongest parts are the explicit workspace/path confinement in local fileops, the webfetch SSRF defenses, the guard container hardening defaults, and the permission-rule system's conservative handling of complex shell commands. The main concerns are documentation drift around the dependency story, a shipped but unused `core/security` prompt-sanitizer package that can create false confidence, container-side DoS/regex-risk surfaces in guard handlers, and stale tracked artifacts. I did not run tests per owner instruction; testing quality is assessed from code/config only.

## 1. Structure

**Layout (observed):**
- `ai_runtime_rex/core/` - engine: agent loop, LLM, tools, permissions, guard, MCP, ACP, hooks, session (`ai_runtime_rex/__init__.py:5-15`).
- `runtime/` - `ai-rex` CLI/REPL app (`runtime/__main__.py:1-40`, `pyproject.toml:14-17`).
- `rexlib/` - rexlib package carried in-wheel (`pyproject.toml:31-49`).
- `ai_runtime_rex/rt/` - built-in `rex rt` prompt using rexlib + bundled gateway (`ai_runtime_rex/rt/__main__.py:9-34`, `ai_runtime_rex/rt/gateway.toml:1-29`).
- `guard/` + `Dockerfile` - Docker guard container entrypoint/image.
- `scripts/`, `packaging/`, `tests/`, `docs/`.

**Positives:**
- Single namespace/version source is clear: `ai_runtime_rex/__init__.py:17` defines `__version__ = "0.4.0"`, and `pyproject.toml:3-4,22-23` uses dynamic version from that attribute.
- Entry points and launchers match the two-mode story: `pyproject.toml:15-17` exposes `ai-rex` and `rex`; `rex:1-15` dispatches bare `rex rt` to `ai_runtime_rex.rt` and `rex rt ARGS` to `runtime`.
- Packaging is explicit rather than discovery-based, reducing accidental package inclusion (`pyproject.toml:27-49`).

**Concerns:**
- **S1 - Stale tracked test artifact.** `test-results.txt` is tracked and reports commit `7990882`, Windows 11, Python 3.14.7, 743 passed / 37 skipped (`test-results.txt:1-20`), which is stale relative to this branch/commit. *Fix:* remove from git if not meant as release evidence, or move to generated/release artifact location and ignore; if kept, clearly label as historical and non-authoritative.
- **S2 - Large, high-responsibility modules.** `ai_runtime_rex/core/permissions/rules.py` (513 lines), `ai_runtime_rex/core/agent/loop.py` (492), `ai_runtime_rex/core/tools/bash.py` (603), `ai_runtime_rex/core/tools/fileops.py` (496), `guard/entrypoint.py` (321) concentrate security-sensitive behavior. Not a bug by itself, but raises review/maintenance risk. *Fix:* continue splitting by responsibility (parsing/evaluation/execution/presentation) and keep security invariants in small audited helpers with focused tests.
- **S3 - Shipped dead security package may mislead.** `ai_runtime_rex/core/security` defines `PromptSanitizer/InputValidator/StructuredPromptBuilder` (`ai_runtime_rex/core/security/__init__.py:7-13`) but production code has no imports of it (`grep -rn "from .security" --include='*.py'` returned none; only tests reference it). It is still packaged by normal package inclusion. *Fix:* either wire it into actual prompt/tool-output boundaries with tests, or move it to `extras/`/dev-only and document it as unused to avoid false confidence.

## 2. Code quality

**Strengths:**
- Local fileops confinement is careful: `_is_absolute_like` rejects cross-OS absolute forms, `resolve_in_workspace` rejects NUL/absolute/~ and enforces `is_relative_to(root)` after resolve (`ai_runtime_rex/core/tools/fileops.py:410-431`); symlink escape is filtered out by `_relative_inside` returning None outside root (`fileops.py:472-492`).
- Bash local execution avoids `shell=True`; commands are run via `run_tree` over argv/string handled by `subprocess.Popen(..., shell=False, ...)` and process-group management (`ai_runtime_rex/core/tools/bash.py:502-567`). Environment is scrubbed (`bash.py:450`).
- Permission evaluation is defensive: deny > ask > allow > buffer > default (`ai_runtime_rex/core/permissions/rules.py:378-419`), command complexity gets an early conservative verdict (`rules.py:422-434`), and dynamic command words in guard mode can force ASK (`rules.py:452-460`).

**Weaknesses / findings:**
- **Q1 - Guard `fs_grep` compiles untrusted regex without the local regex guard.** Inside the container, `fs_grep` does `regex = re.compile(pattern)` and scans all files (`guard/entrypoint.py:248-261`). Local grep uses `compile_safe`/deadline/limits (`ai_runtime_rex/core/tools/fileops.py:349-376`, `regex_guard` imported at `fileops.py:20`). A pathological pattern can cause CPU-heavy backtracking in the guard process. Container limits mitigate blast radius but not availability. *Fix:* apply the same regex safety checks (length/nested-repeat rejection, timeout/line cap strategy) in `guard/entrypoint.py` or reuse a shared safe-regex helper copied into guard.
- **Q2 - Guard `bash.exec` merges caller-supplied env into process env.** `run_env = {**os.environ, **(env or {})}` (`guard/entrypoint.py:174-179`) allows tool callers to override env vars inside the container. This is inside the sandbox boundary, but it can still disable safety-sensitive behavior or alter command resolution. *Fix:* whitelist allowed env keys or strip dangerous keys (`PATH`, `LD_PRELOAD`, `PYTHON*`, `GIT_*`, etc.) before merge; document the intended contract.
- **Q3 - `shell=True` inside guard is intentional but should stay tightly scoped.** `guard/entrypoint.py:177` executes `command, shell=True`. This is expected for a shell tool, and the container has hardening (`Dockerfile:22-50`, `guard/__init__.py:115-144`). Still, any future feature that passes unsanitized structured data into shell commands inside guard will inherit shell parsing risks. *Fix:* keep this boundary explicit in docs/code comments, ensure no new call sites build shell commands from untrusted structured fields without quoting/argv form where possible.
- **Q4 - Broad exception swallowing in some paths.** Examples: guard notification handler ignores exceptions (`guard/entrypoint.py:70-75`), post hooks are caught and appended as notes (`ai_runtime_rex/core/agent/gate.py:347-359`), some MCP/guard readiness paths degrade silently. This favors robustness but can hide operational/security-relevant failures. *Fix:* log/debug-count swallowed exceptions in diagnostic paths (stderr/log file) while keeping user-facing output safe.

## 3. Architecture

**Strengths:**
- Clear layer boundaries are stated and mostly reflected in structure: core engine vs runtime vs rexlib vs extras (`ai_runtime_rex/__init__.py:5-15`, `pyproject.toml:31-43`).
- Two user-facing CLIs are intentionally separated: `ai-rex` -> `runtime.__main__`, `rex` -> `ai_runtime_rex.cli.launch`/`rexlib` prompt for bare `rt` (`pyproject.toml:15-17`, `rex:11-15`, `ai_runtime_rex/cli/launch.py:1-13,194-231`).
- Permission gate composes rules, hooks, and asker with conservative precedence (`ai_runtime_rex/core/agent/gate.py:7-23,225-259`).

**Concerns:**
- **A1 - Security features are split across layers with uneven parity.** Local fileops uses `compile_safe` for grep patterns before execution (`fileops.py:269,352`), but guard `fs_grep` does not (`guard/entrypoint.py:248-261`). *Fix:* share a single validation policy/spec for path and regex constraints across host and guard implementations.
- **A2 - Compatibility/legacy surface is large.** There are shims, legacy env/config names, old guard image fallback, and deprecated alias packages (`ai_runtime_rex/core/config/paths.py:7-10,99-108`, `guard/__init__.py:29-110`). Necessary for migration, but increases behavior matrix. *Fix:* publish a removal timeline and telemetry-free deprecation counters in doctor/sysinfo where appropriate.
- **A3 - `core/security` is architecturally ambiguous.** It looks like a security boundary but is not on production paths. *Fix:* decide "active control" or "remove/quarantine"; don't leave semi-security code in core.

## 4. Testing

**Not run (owner instruction).** No pytest/unittest/tox/collect-only commands executed.

**Observations from code/config:**
- Pytest is configured in `pyproject.toml` (`testpaths=["tests"]`, `addopts="-m 'not live'"`, `live` marker defined) (`pyproject.toml:64-71`).
- There is a large `tests/` tree (190 files reported by `git ls-files | sed...` count). I did not assess pass/fail status.
- There are tests for security modules, but they target the currently unused `runtimelib.security`/`core.security` surface (`tests/test_security.py:9`, `tests/test_sanitizer_zero_width.py:9`), which reinforces the "dead-but-tested" ambiguity.

**Testing concerns:**
- **T1 - No current execution evidence.** I cannot confirm green status for this commit. *Fix:* run the documented suite in CI/dev and publish current artifact; remove stale `test-results.txt` or mark historical.
- **T2 - Guard parity tests should cover adversarial regex/env cases.** Given Q1/Q2, ensure guard fs_grep/bash env behavior has explicit security regression tests matching local tool constraints where intended.

## 5. Security

**Strengths:**
- Guard container defaults are hardened: non-root user, read-only rootfs, `no-new-privileges`, all caps dropped, pids/cpu/memory limits, no network by default, tmpfs for /tmp and /var/tmp (`Dockerfile:18-50`, `ai_runtime_rex/core/guard/__init__.py:115-144`).
- Webfetch has solid SSRF-oriented checks: http/https only, resolves host, blocks non-public/private/local/link-local/multicast/reserved/unspecified unless explicitly allowed, pins connection to resolved IP, rechecks redirects, no env proxy use (`ai_runtime_rex/core/tools/webfetch.py:7-22,52-112,227-313`).
- Local tools confine file paths to workspace and scrub env for local bash; git push is blocked as guard rail (`fileops.py:410-431`, `bash.py:425-464,583-590`).
- Permission system defaults to conservative behavior for complex/dynamic shell commands (`rules.py:20-45,288-303,422-460`).

**Concerns:**
- **SEC1 - ReDoS/CPU exhaustion in guard grep handler.** Untrusted regex compiled directly in container (`guard/entrypoint.py:248-261`). *Fix:* same as Q1; add pattern complexity/timeout guard.
- **SEC2 - Guard env merge allows caller-controlled overrides inside container.** (`guard/entrypoint.py:174-179`). *Fix:* same as Q2; env allowlist/blocklist.
- **SEC3 - Prompt-injection defense surface appears incomplete/unused.** `core/security` sanitizer exists but is not wired into production paths (`core/security/__init__.py:7-13`; no production imports found). Tool outputs/web content still enter model context through normal tool flow; absence of active sanitization/labeling layer should be explicit. *Fix:* either integrate structured prompt zones/sanitization where model-visible tool output is assembled, or document the threat model clearly and remove dead module.
- **SEC4 - Secrets in git history check (limited).** I ran `git log -p -S"api_key" --all -- . ':(exclude)tests' | head -60` and saw review/documentation additions, no obvious secret value. I did not do an exhaustive secret scan. *Fix:* run a dedicated secret scanner (gitleaks/trufflehog) in CI; keep masking rules in config display (`ai_runtime_rex/core/config/config.py:163-215`).

## 6. Documentation

**Strengths:**
- README is clear about modes, install paths, guard, and known limitations (`README.md:19-48,60-121`).
- `docs/INDEX.md` gives a useful map and reading order (`docs/INDEX.md:1-67`).
- Rename and compatibility notes are present (`README.md:13-17`, `docs/RENAME-AI-REX.md` referenced).

**Concerns:**
- **D1 - Dependency story is inconsistent.** README states "Python standard library only (plus `kikolib`...)" (`README.md:10`) and "Production code uses the standard library and kikolib only" (`README.md:163-164`), but `pyproject.toml:9` requires `py-vision-free>=1.0.1,<2`, and `ai_runtime_rex/cli/app.py:14` imports `py_vision_free`. Installers also extract py-vision-free (`scripts/install_ai_rex.py:65,117-118`). *Fix:* update README/docs to accurately describe runtime deps: stdlib + kikolib + py-vision-free (and explain where each is used).
- **D2 - Stale `test-results.txt` at repo root is misleading documentation/evidence.** (`test-results.txt:1-20`). *Fix:* remove or clearly archive as historical with date/commit context; don't keep as current status signal.
- **D3 - Review/procedure artifacts accumulate in docs root.** Multiple review files in `docs/` (and this report adds another) can confuse "current" vs "historical" docs. `docs/INDEX.md` lists some reviews, but not all recent ones. *Fix:* add a reviews index section or move dated reviews under `docs/reviews/`.

## 7. Docs vs code

| Claim | Evidence | Status |
|---|---|---|
| "Python 3.12 or newer" required | `pyproject.toml:7` `requires-python = ">=3.12"`; `scripts/install_ai_rex.py:40,45` MIN_PYTHON (3,12) | ok |
| "Python standard library only (plus `kikolib`...)" / "Production code uses standard library and kikolib only" | `README.md:10,163-164`; but `pyproject.toml:9` includes `py-vision-free>=1.0.1,<2`; `ai_runtime_rex/cli/app.py:14` imports `py_vision_free`; `scripts/install_ai_rex.py:65,117-118` extracts it | false |
| `rex rt` with no args is the rexlib prompt; `rex rt ARGS` runs ai-rex engine | `README.md:56-63`; `rex:11-15` dispatches to `ai_runtime_rex.rt` or `runtime`; `ai_runtime_rex/rt/__main__.py:9-34` uses `rexlib.GatewayConfig/cli.workflow` and bundled gateway | ok |
| `rex ui` and `rex web` are not built yet (exit code 2) | `README.md:65-66`; `ai_runtime_rex/cli/launch.py:27,91,104-105,225-227,230-231` prints `not built yet` and returns `EXIT_USAGE=2` | ok |
| Docker guard: read-only root, no capabilities, no-new-privileges, network off by default | `README.md:31-33`; `ai_runtime_rex/core/guard/__init__.py:115-144` sets `--read-only`, `--tmpfs`, `--security-opt no-new-privileges=true`, `--cap-drop ALL`, default `--network none`; `Dockerfile:33-50` non-root user/read-only env | ok |
| `git push` is blocked as guard rail, not a boundary | `README.md:33`; `ai_runtime_rex/core/tools/bash.py:434-439,583-590` blocks matching `git push` with explicit guard-rail comment | ok |
| Local bash runs without `shell=True` | `tests/test_local_safety.py:189` claim; `ai_runtime_rex/core/tools/bash.py:502-567` uses `subprocess.Popen(..., shell=False, ...)` in process group/job | ok |
| Webfetch refuses private/local addresses and only allows http/https | `ai_runtime_rex/core/tools/webfetch.py:9-21,52-79,227-235` checks scheme/host, resolves and blocks non-public IP classes; `allow_private` only when host-configured | ok |
| Webfetch rechecks redirects and limits redirects/size/time | `ai_runtime_rex/core/tools/webfetch.py:38-43,283-313` max redirects 5, deadline 20s, 2MB cap, redirect target rechecked via `_get` and optional `redirect_check` | ok |
| Config dir `~/.config/ai-rex`, env prefix `AI_REX_`, legacy names supported | `README.md:15-16`; `ai_runtime_rex/core/config/paths.py:7-16,19-21,99-113` defines `APP_NAME="ai-rex"`, `ENV_PREFIX="AI_REX_"`, legacy prefixes/dirs and migration | ok |
| `ai-rex` command modes include `--jsonl` and `acp` / JSONL bridge & ACP | `README.md:34-36`; `pyproject.toml:16` entry `ai-rex = runtime.__main__:main`; files exist `tests/test_jsonl_bridge.py`, `tests/test_acp.py`, `ai_runtime_rex/core/acp/server.py` (presence/structure). CLI flag behavior not executed. | ok (structure present; runtime behavior unverified) |
| Installers create `rex.config` from example only when missing, never overwrite existing | `scripts/install_ai_rex.py:73-90`; `install.sh` comment and behavior delegates to installer (`install.sh:7-18,79-82`) | ok |
| Every install carries pinned kikolib wheel `kikolib==0.3.1` | `README.md:92-98`; `Dockerfile:30`; `pyproject.toml:9` requires `kikolib>=0.3.1,<0.4`; `scripts/install_ai_rex.py:49,65,117-118` uses kikolib wheel extraction | ok |

## 8. Packaging

**Strengths:**
- Explicit package list in `pyproject.toml` avoids accidental discovery; `rexlib` package-dir mapping is explicit (`pyproject.toml:27-49`).
- Docker image pins kikolib and uses non-root user (`Dockerfile:30,22,47`).
- `.gitignore` covers common build/cache artifacts (`.gitignore:2-20`).

**Concerns:**
- **P1 - README dependency description does not match packaging metadata.** `pyproject.toml:9` includes `py-vision-free`; README omits it in key dependency sentences. *Fix:* update README/packaging docs.
- **P2 - Stale tracked artifact `test-results.txt`.** Tracked at repo root and stale (`test-results.txt:1-20`, `git ls-files` shows it). *Fix:* remove or move under ignored/generated release evidence.
- **P3 - Installer complexity and privilege-adjacent behavior need careful docs.** Windows PATH modification/user prompts and legacy trace cleanup are documented in script header (`scripts/install_ai_rex.py:7-26`), but this is security-sensitive operational behavior. *Fix:* keep explicit "what changes outside DEST" section in README/USAGE with exact locations and opt-out flags.
- **P4 - `py-vision-free` is a declared dependency but appears only used by optional/hidden TUI path.** `ai_runtime_rex/cli/app.py:14-17` imports it; `rex cli` is hidden in 0.4.0 (`ai_runtime_rex/cli/launch.py:28-29,219-223`). This may be acceptable, but it expands install surface for a disabled mode. *Fix:* either document clearly or make it an extra if truly optional.

## 9. Suggested improvements (prioritized)

1. **Fix dependency documentation drift (D1/P1).** Update README and docs to include `py-vision-free` accurately. Evidence: `README.md:10,163-164`, `pyproject.toml:9`, `ai_runtime_rex/cli/app.py:14`.
2. **Harden guard `fs_grep` against ReDoS (Q1/SEC1).** Port `compile_safe`/limits/timeouts to `guard/entrypoint.py:248-261`.
3. **Constrain guard `bash.exec` env overrides (Q2/SEC2).** Validate/allowlist env keys before merging at `guard/entrypoint.py:174-179`.
4. **Resolve `core/security` dead-code ambiguity (S3/SEC3).** Wire into production or move out of core; update tests/docs accordingly. Evidence: `ai_runtime_rex/core/security/__init__.py:7-13`, no production imports.
5. **Remove or archive stale `test-results.txt` (S1/D2/P2).** `test-results.txt:1-20`.
6. **Add guard/local parity security tests.** Especially for regex complexity, env override behavior, and path handling edge cases. Evidence: `fileops.py:269,352` vs `guard/entrypoint.py:248-261`.
7. **Document security boundaries more sharply.** Make it explicit which controls are "guard rail" vs "boundary" (git push, prompt sanitizer status, local tools). Evidence: `bash.py:583-586`, missing active sanitizer wiring.
8. **Consider making `py-vision-free` optional if `rex cli` remains hidden.** Evidence: `pyproject.toml:9`, `cli/launch.py:28-29,219-223`, `cli/app.py:14`.
9. **Improve observability for swallowed exceptions in critical paths.** Add debug logging counters/trace hooks without noisy default output. Evidence: `guard/entrypoint.py:70-75`, `gate.py:347-359`.
10. **Create a docs/reviews index or move dated reviews under `docs/reviews/`.** Reduces doc root noise and stale-status confusion. Evidence: `docs/INDEX.md` reviews section vs many root review files.

## 10. What I could not verify

- **Test execution and current pass/fail status.** Owner instruction forbade running tests; I did not run pytest/unittest or collect-only.
- **Runtime behavior of CLI/REPL/ACP/JSONL/MCP beyond static inspection.** I did not run `ai-rex`, `rex`, or protocol commands.
- **Docker/Podman runtime behavior and guard image build.** No container build/run was performed.
- **Installers on clean Windows/macOS/BSD environments.** I inspected scripts only.
- **Network-dependent behavior of websearch/providers/MCP servers.** No network calls made.
- **Whether any secrets exist outside the limited git-history grep.** I only did a quick `git log -p -S"api_key"`/`"password"` spot check.
- **Actual prompt-injection resilience in end-to-end model interactions.** Static review only.


## Cross-check with earlier reviewers

I read `docs/BIG_PICKLE_REVIEW.md` and `docs/DEEPSEEK_REVIEW.md` only after saving the independent draft above. `docs/FLINT_REVIEW_2026-12-03.md` was not present.

### Big Pickle (reviewed 2ca491b, ran product + full suite)

| Finding | Verdict | Notes |
|---|---|---|
| R1 - `Agent.stream` leaks `rex-session` worker on early close (`api.py:74`/close propagation) | **Confirm** | `ai_runtime_rex/api.py:78-86` delegates to `self._session.stream(text)` and yields from it without holding/closing the inner iterator; `GeneratorExit` will close only the outer generator. I missed this. |
| R2 - `path_fits_choice` misclassifies Windows path on POSIX host (`bash_util.py:77`) | **Confirm** | `ai_runtime_rex/core/tools/bash_util.py:80` uses `os.path.basename(path)`, which does not split `\` on Linux; a Windows `powershell.exe` path can be misclassified. I missed this. |
| R3 - `is_loopback` does not unwrap IPv4-mapped IPv6 (`rexlib/providers/transport.py:27`) | **Confirm** | `rexlib/rexlib/providers/transport.py:27-33` returns `ipaddress.ip_address(host).is_loopback` with no `.ipv4_mapped` handling; `::ffff:127.0.0.1` is not treated as loopback. Fails closed, but false negative. I missed this. |
| R4 - flaky `test_guard_copysync.py:147` relies on `iterdir()` order | **Confirm** | `tests/test_guard_copysync.py:147` compares `[p.name for p in ws.iterdir()]` to a fixed list. Test-only defect. I missed this. |
| D1 - Two prompts, two configs, two models (`rex rt` vs `ai-rex`) | **Confirm** | `rex:11-15` routes bare `rex rt` to `ai_runtime_rex.rt`; `ai_runtime_rex/rt/__main__.py:18-30` loads `GatewayConfig.from_toml(config_path())` and runs `rexlib.cli`. `runtime/__main__.py`/`setup.py` path uses ai-rex config. I noted the split but underweighted the user-facing coherence problem. |
| D2 - Guard applies ordinary workspace writes without per-file approval | **Confirm (design/docs caveat)** | Guard copy sync validates/applies changes (`ai_runtime_rex/core/guard/copyapply.py`, copyclient flow) but ordinary edits are not per-file user-approved; holds are for bulk/large/special cases per docs/design. Security boundary is still useful, but docs should state threat model explicitly. |
| D3 - Local file tools reject absolute paths; model wastes round trip | **Confirm** | `ai_runtime_rex/core/tools/fileops.py:426-427` rejects absolute-like paths. Security-positive; tool description should hint "workspace-relative paths" or accept workspace-internal absolute paths. |
| D4 - `docs/design/STATUS.md` drifts from implementation | **Cannot verify fully** | Plausible from repo contents and Big Pickle's evidence; I did not audit STATUS.md against every plan item. |
| D5 - Installer checks guard image exists, not compatible | **Cannot verify fully** | I did not inspect `scripts/install_check.py` deeply enough; the stale-image `ws.changes` failure reported by Big Pickle is plausible given RPC method evolution. Needs a version/RPC handshake. |
| D6 - Review filename convention inconsistent | **Confirm (minor)** | Existing review files use mixed naming styles; procedure recommends `docs/review-<machine>-<model>-<date>.md`. Not a product bug. |
| Suite result 15 failed, 3902 passed, 54 skipped, 4 deselected | **Cannot verify** | I did not run tests by owner instruction. |

### DeepSeek (reviewed 2ca491b, no tests run)

| Finding | Verdict | Notes |
|---|---|---|
| DOC1/DOC2 - "stdlib only plus kikolib" claim false because `py-vision-free` is a real dependency | **Confirm** | `README.md:10,163-164`; `pyproject.toml:9` requires `py-vision-free>=1.0.1,<2`; `ai_runtime_rex/cli/app.py:14` imports `py_vision_free`; `scripts/install_ai_rex.py:65,117-118` extracts it. I independently found this. |
| DOC3 - JSONL bridge "used by C++ TUI, Qt GUI, web front-end" is aspirational/stale | **Cannot verify fully** | Bridge files exist; I did not confirm external consumers. Wording should be careful if those apps are not in this repo. |
| DOC4 / P3 - `TESTING.md` packaging description stale; `test-results.txt` stale tracked artifact | **Confirm (test-results.txt); Cannot verify fully (TESTING.md)** | `test-results.txt:1-20` is stale/tracked. I did not fully audit `TESTING.md` packaging text against `packaging/build-deb.sh`. |
| Q1/S1 - Dead `core/security` sanitizer package, not wired into production | **Confirm** | `ai_runtime_rex/core/security/__init__.py:7-13` exports sanitizer classes; no production imports found outside package; tests reference it. Packaged and potentially misleading. |
| Q2 - Large parser/executor modules (`bash_parse.py`, `bash.py`, `acp/server.py`, `mcp/__init__.py`) | **Confirm** | Large security-sensitive modules increase maintenance/review risk; I noted similar concern. |
| A1/P1 - Advertised compatibility aliases `orchestrator` and `rex_runtime_lib` not shipped in wheel/installers | **Partially confirm** | `README.md:149` promises `orchestrator/, runtimelib/, rex_runtime_lib/` aliases. `pyproject.toml` packages include `ai_runtime_rex.extras.orchestrator` and `runtimelib` but no top-level `orchestrator` or `rex_runtime_lib`; `scripts/install_ai_rex.py:50` PACKAGES has `ai_runtime_rex,runtime,runtimelib`. So top-level `orchestrator` and `rex_runtime_lib` alias packages appear missing from installed artifacts; `runtimelib` is shipped. I did not build a wheel to prove runtime import behavior. |
| T1 - `test_doc_links.py` coverage narrower than `docs/INDEX.md` claims | **Cannot verify fully** | I did not inspect `tests/test_doc_links.py`; the claim is plausible and easy to check. |
| "No live secrets found" in quick history grep | **Confirm (limited)** | My quick `git log -p -S"api_key"/"password"` spot checks showed review/docs text, no obvious live secret. Not exhaustive. |

### Findings they missed (from my review)

- **SEC1/Q1 - Guard `fs_grep` compiles untrusted regex without `compile_safe`/limits.** `guard/entrypoint.py:248-261` uses `re.compile(pattern)` directly; local fileops applies `compile_safe` and deadlines (`ai_runtime_rex/core/tools/fileops.py:269,349-376`). Container limits reduce impact, but this is a guard-side DoS/ReDoS surface.
- **SEC2/Q2 - Guard `bash.exec` merges caller env into process env.** `guard/entrypoint.py:174-179` does `run_env = {**os.environ, **(env or {})}` with no key filtering. Inside sandbox, but still allows env manipulation.
- **P4 - `py-vision-free` dependency appears tied to hidden `rex cli` TUI path.** Declared in `pyproject.toml:9`, imported by `ai_runtime_rex/cli/app.py:14`, while `rex cli` is hidden in 0.4.0 (`ai_runtime_rex/cli/launch.py:28-29,219-223`). Install surface may be larger than needed.
- **Docs/reviews organization noise.** Multiple dated reviews in docs root; index does not cover all recent review artifacts.

## Scores (1-10)

| Area | Score | Rationale |
|---:|---:|---|
| Structure | 8 | Clear engine/runtime/library/extras split; large modules and dead security island remain. |
| Code quality | 7 | Defensive path/permission/webfetch work; real defects found by Big Pickle (R1-R3) and some guard-side validation gaps. |
| Architecture | 7 | Good guard/permission boundaries; two prompt/config stacks create coherence debt (D1). |
| Testing | 6 | Large suite exists but I did not run it; Big Pickle reports 15 failures including 3 product defects and 1 flaky test. |
| Security | 8 | Strong guard defaults, SSRF protections, env scrubbing, workspace confinement; issues are mostly DoS/parity/docs, R3 fails closed. |
| Documentation | 7 | Extensive docs, but dependency story is inaccurate and some status/packaging/review artifacts drift. |
| Packaging | 7 | Explicit packaging/versioning and guard hardening; stale tracked artifact and alias/dependency clarity issues. |
| Overall | 7.5 | Usable, security-conscious codebase with real small defects and documentation/coherence drift to fix before confident release. |

## Bottom line

The codebase has solid security fundamentals (guard isolation, path confinement, SSRF checks, conservative permission rules), but it is not yet "one coherent product": `rex rt` and `ai-rex` diverge in config/model UX, and Big Pickle confirmed real defects including an `Agent.stream` cleanup leak. Fix the confirmed R1-R4 issues, correct dependency/docs drift (especially the stdlib-only claim), and tighten guard grep/env parity to make this a confident 8+.
