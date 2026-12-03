# Big Pickle review — ai-runtime-rex

Date: 2026-12-03
Branch: `refactor/ai-runtime-rex` @ `2ca491b`
Machine: `peterk-ThinkPad-L430` (Linux Mint 22.3, kernel 7.0.0-44-generic, x86_64)
Python: 3.12.3 (`/usr/bin/python3`); dev venv `/home/peterk/rex/.venv` (pytest 9.2.0)
Model: Big Pickle (opencode)
Scope: full tree at `2ca491b` — `ai_runtime_rex/`, `rexlib/`, `runtime/`, `guard/`, `race/`, `scripts/`, `tests/`, `docs/`
Mode: installed product (`~/.local/share/ai-rex`, wrappers `rex` + `ai-rex`), real console + JetBrains-JediTerm pty, Docker guard, full test suite.

> This report is findings-only. No code was changed. The intent is to hand concrete, verified
> defects and design critiques to the team that owns the code.

---

## 1. Summary and verdict

The product is **usable today**: `rex rt` and `ai-rex` both start and run in a normal terminal and in an
IntelliJ/JediTerm pty; the permission gate, the Docker copy-mode guard, workspace writes and clean shutdown all
work end to end after the guard image is rebuilt. The engineering discipline is high (3902 passing tests,
permissions/sandbox coverage, code-shape budget, docs).

The weak point is **coherence, not capability**: there are two prompts, two config files and two default models,
and the one a user edits (`rex.config`) is ignored by `rex rt`. There are also 4 confirmed, reproducible defects
(one thread leak, two small correctness bugs, one flaky test). None blocks day-to-day use; all should be fixed
before calling it "one product".

**Verdict: strong engineering, fragmented UX. Ship-with-fixes.**

---

## 2. What was verified manually (end-to-end)

All of the following were run against the installed product, not just imported code.

| Check | Result |
|---|---|
| `rex --version` / `ai-rex --version` | `0.4.0` both |
| `rex doctor` | config yes, backend HTTP 200, `py-vision-free` yes, `rt` works |
| `rex sysinfo` | detects `host_app=intellij` from `TERMINAL_EMULATOR=JetBrains-JediTerm` |
| `rex rt` in a normal pty: `/help`, `/tools`, `/quit` | works, exits 0 |
| `rex rt` in a simulated JetBrains pty | identical behaviour |
| REPL permission gate: deny a write with `n` | edit denied, no file written |
| REPL permission gate: allow a write with `y` | file written on host, content correct |
| `ai-rex` full REPL in pty | starts, `/help`, `/exit` |
| Docker guard copy-mode write | `ws.changes` applied, file lands on host, sync report `1 applied` |
| Guard clean `/exit` | copy volumes removed, no leftovers |
| One-shot `rex rt -i ... --no-tools` | returns the model answer, exit 0 |
| One-shot with a read tool through the guard | reads `calc.py`, no sync error (after image rebuild) |

Operational note: the pre-existing `ai-rex-guard:latest` image was **stale** relative to `2ca491b` and lacked the
`ws.changes` RPC, so the first tool run failed with `Guard error: Method not found: ws.changes`. A
`docker build -t ai-rex-guard:latest .` fixed it. `install.sh` only checks that the image exists; it does not
verify the RPC/version contract. See finding D5.

---

## 3. Test suite

Command:

```bash
cd /home/peterk/rex && .venv/bin/python -m pytest -q
```

Result:

```
15 failed, 3902 passed, 54 skipped, 4 deselected, 8 warnings, 280 subtests passed in 292.79s
```

Every failure was triaged by reading the test and the code it exercises. Categories below.

### 3.1 Confirmed product defects (4)

#### R1 — `Agent.stream` leaks the `rex-session` worker on early close (embedding API)

- File: `ai_runtime_rex/api.py:74`
- Test: `tests/test_stream_characterisation.py::test_early_break_interrupts_the_loop_and_ends_the_worker`
- Symptom: after `gen.close()` (or `break`), the worker thread `rex-session` is still alive, `_sink` is still set
  and `interrupt_requested()` is `False`. Confirmed in isolation, deterministic (3/3 runs).
- Cause: `Agent.stream` is a delegating generator:
  ```python
  for ev in self._session.stream(text):
      ...
      yield ev
  ```
  `close()` raises `GeneratorExit` in the *outer* generator only. The inner `Session.stream` generator is left
  suspended; its `finally` (clear `_sink`, `interrupt()`, `worker.join()`, `_closing=False`) runs later under GC,
  not synchronously. So cleanup is deferred and the worker keeps running.
- Evidence: manual reproduction showed `after close, alive: [('rex-session', True)]`, `interrupt: False`,
  `sink: <queue.Queue ...>` while `gen.gi_frame is None`.
- Suggested fix: hold the inner iterator and close it in a `finally`:
  ```python
  inner = self._session.stream(text)
  try:
      for ev in inner:
          ...
  finally:
      inner.close()
  ```
  (or rework the filtering into `yield from` so `close()` propagates).
- Impact: in-process consumers (ERP embedding, any script using `Agent.stream`) leak one thread per abandoned
  stream. The CLI path is unaffected because it uses `Session.stream` directly.

#### R2 — `path_fits_choice` misclassifies a Windows path on a POSIX host

- File: `ai_runtime_rex/core/tools/bash_util.py:77`
- Test: `tests/test_review_fixes_bash.py::test_stale_powershell_path_is_not_used_as_bash`
- Symptom: `resolve_shell("bash", nt=True, path=r"C:\...\powershell.exe", ...)` returns the PowerShell executable
  as the bash shell.
- Cause: `os.path.basename(path)` on Linux does not split backslashes, so `name` becomes the whole
  `c:\windows\...\powershell.exe`, which does not start with `powershell`/`pwsh`; `is_ps` stays `False`.
- Suggested fix: split on both separators regardless of host OS, e.g.
  `name = path.replace("\\", "/").rsplit("/", 1)[-1].lower()` (or `PureWindowsPath(path).name`).
- Impact: on non-Windows hosts that receive a Windows-style `tools.shell_path`, a stale `powershell.exe` can be
  used as `bash`. Narrow, but it is exactly the regression the test exists to prevent.

#### R3 — `is_loopback` does not unwrap IPv4-mapped IPv6

- File: `rexlib/rexlib/providers/transport.py:27`
- Test: `tests/test_rexlib_gateway_config.py::test_key_endpoint_hosts[http://[::ffff:127.0.0.1]:4000/v1-True]`
- Symptom: `http://[::ffff:127.0.0.1]:4000/v1` with a `key_env` is refused with
  `refusing to send credentials over plain http to ::ffff:127.0.0.1`.
- Cause: `ipaddress.ip_address("::ffff:127.0.0.1").is_loopback` is `False` (it is an IPv6 address whose
  `.ipv4_mapped` is `127.0.0.1`).
- Suggested fix: `a = ipaddress.ip_address(host); return a.is_loopback or bool(getattr(a, "ipv4_mapped", None) and a.ipv4_mapped.is_loopback)`.
- Impact: fails **closed** (safe), but rejects a legitimate loopback endpoint — a false negative for users who
  write the IPv6-mapped form.

#### R4 — flaky test relies on filesystem iteration order

- File: `tests/test_guard_copysync.py:147`
- Symptom (deterministic on this machine):
  `assert ['b.txt', 'c.txt', 'a.txt'] == ['a.txt', 'b.txt', 'c.txt']`
- Cause: `[p.name for p in ws.iterdir()]` — `iterdir()` order is not guaranteed.
- Suggested fix: compare `sorted(p.name for p in ws.iterdir())`.
- Product code is correct; this is a test-only defect, but it makes CI red for an unrelated reason.

### 3.2 Test/hygiene failures (not product defects)

- `tests/test_main_cli_characterisation.py:73` — `OLD_ARGPARSE = sys.version_info < (3, 13)` is off by one.
  argparse started quoting `choices` in **3.12**, not 3.13. 3 golden tests fail on Python 3.12. Fix threshold to
  `< (3, 12)` (and regenerate the `@py<3.13`/`@py<3.12` golden split deliberately).
- `tests/test_code_shape.py` — `scripts/linux_rt_shots.py` is 505 lines (limit 500).
- `tests/test_no_hardcoded_paths.py` — `race/racelib/{engine,run,verify}.py` docstrings mention `/home/dev`
  (container path, but the test does not allow it).
- `tests/test_private_names.py` — `docs/design/2026-12-02-cluster-edition.md`, `docs/INDEX.md:52`,
  `docs/design/STATUS.md:37` contain a private name.
- `tests/test_mypy_typed_modules.py` — the dev `.venv` lacks `kikolib` and `py_vision_free` (import-not-found),
  and two modules (`ai_runtime_rex/core/tools/diagram.py`, `runtime/repl_helpers.py`) are already clean but still
  listed in the mypy override TODO.
- `tests/test_rexlib_package.py`, `tests/test_rexlib_import_layouts.py`, `tests/test_root_wheel.py` — the dev
  `.venv` lacks `setuptools`; the wheel tests fail (intentionally, they never skip).

---

## 4. Architecture and design critique

### Strengths

- **Copy-mode guard is the standout design.** The container never sees a bind mount of the host folder; a manifest
  lives in a separate volume; changes come back through `ws.changes`, are validated with name rules and baseline
  hashes, and large deletes / big files are held for approval. This is a real sandbox boundary, not a promise.
- **Permission boundary is predictable.** Reads are free; every write/command asks; outward tools (`webfetch`,
  `websearch`) always ask with no "always". This is the right default for a coding agent in someone's repo.
- **`api.py` is the right abstraction** for in-process use (even though R1 affects its stream cleanup).
- **Clean shutdown** removes copy volumes; no Docker leftovers after `/exit`.
- **Layered provider/transport with a loopback/HTTPS key policy** is the correct shape.

### Concerns

**D1 — Two prompts, two configs, two models (the biggest issue).**

| | `rex rt` | `ai-rex` |
|---|---|---|
| Prompt | `rexlib.cli` | `runtime` (legacy ai-rex prompt) |
| Config | `gateway.toml` (built-in, or `<install>/gateway.toml`, or `AI_REX_GATEWAY`) | `rex.config` |
| Default model observed | **sonnet** | **nemotron-ultra** |
| Tools | local (`cli.unsafe_local_tools`) behind permission gate | Docker guard copy-mode |

A user edits `rex.config` (`model = nemotron-ultra`) and then runs `rex rt`, which silently uses `sonnet` from the
built-in `gateway.toml`. The installer does not place a `gateway.toml` in the install folder, so this is the
default path for everyone. This is the single most likely source of "why is it using the wrong model?" support
questions. Either `rex rt` must read `rex.config`, or both prompts must share one source of truth (or `rex rt`
must print a loud one-line notice when it ignores `rex.config`).

**D2 — Guard applies workspace writes without per-file approval.**

In guard mode a plain `fileops write guard_out.txt` completed and synced to the host with no permission prompt
(`copy sync: 1 applied, 0 held`). Approval is reserved for bulk deletes and oversized files. That protects the
host from the container, but it does **not** give the user a "review before it lands in my repo" gate. This is a
legitimate coding-agent design, but it must be stated explicitly, because "guard" reads like "nothing lands
without me".

**D3 — Local file tools reject absolute paths, and the model learns this the hard way.**

`ai_runtime_rex/core/tools/fileops.py:427` raises `absolute paths are not allowed`. The model, which is told the
workspace path in the banner, tried an absolute path first, got `PermissionError`, then retried relative. It
recovers, but every such turn wastes a round trip. Put "use workspace-relative paths" in the tool description /
schema, or accept absolute paths that resolve inside the workspace.

**D4 — Docs drift.**

`docs/design/STATUS.md` reports the 2026-11-30 plan stages as not built (`-`) although the tree clearly contains
implementations. That erodes trust in the status doc for exactly the readers it is meant for.

**D5 — Installer checks that the guard image exists, not that it is compatible.**

The stale `ai-rex-guard:latest` (4 days old) lacked `ws.changes`; the failure surfaced only on the first sync. Add
a cheap RPC/version handshake in `install_check` / `rex doctor` (e.g. call a `ws.hello`/`version` method and
compare to the code's expected protocol), and tell the user to rebuild when it differs.

**D6 — Docs vs code naming drift for reviews.** Minor: `docs/REVIEW-PROCEDURE.md` asks for
`docs/review-<machine>-<model>-<date>.md`, but older reviews use ad-hoc names (`flint-review.md`,
`mint-baem-free-review.md`, `nemotron-ultra-review.md`). Not a bug; just pick one convention.

---

## 5. Security review

- **Good:** no secrets in source; key policy sends a key only over HTTPS or to a loopback host; outward tools
  always ask; guard copy-mode prevents direct host access; `scrubbed_env` strips secret-looking variables;
  `blocks_git_push` exists; path resolution rejects `..`, NUL and traversal outside the workspace.
- **R3** is the only correctness issue in the security layer, and it fails closed.
- **R2** can pick the wrong shell executable on a POSIX host when a Windows `shell_path` leaks in; it is a
  correctness bug with a security edge (running commands in a shell the user did not choose).
- **D2 deserves a docs sentence** so users understand the threat model: "guard isolates the host from the
  container; it does not require approval for ordinary workspace edits."
- I did not find committed credentials or `eval`/`exec` of untrusted model output; command execution goes through
  the configured shell with timeout and env scrub.

---

## 6. Documentation

Strengths: extensive and mostly accurate (`README.md`, `docs/REX-USER-GUIDE.md`, `docs/USAGE.md`,
`docs/guard-docker.md`, `docs/AI-REX-AGENT-API.md`, design docs). The guard doc correctly says the image tag must
match `docker_guard.image` and that old tags are fallbacks.

Concerns: `STATUS.md` drift (D4), the two-config split is under-explained for `rex rt` (D1), and the review
filename convention is inconsistent (D6).

---

## 7. Packaging and install

- Installer worked after supplying the `py_vision_free` wheel (`build/pyvision-wheel/`) and the cached
  `kikolib` wheel; it does not download dependencies itself by design.
- Old `~/.local/bin/rex` (not made by this installer) is preserved as `rex.before-install`; the new installer does
  not overwrite unknown wrappers. Good, safe behaviour.
- `rex.config` was preserved untouched. Good.
- The guard image is **not** rebuilt by the installer; see D5.
- `build/` wheels are correctly git-ignored.

---

## 8. Suggested improvements (prioritised)

1. **Fix R1** (`Agent.stream` close propagation). It is the only leak that affects embedders.
2. **Unify the config story (D1).** Make `rex rt` honor `rex.config` (or share one file), and make the model
   visible in `rex doctor` per command.
3. **Fix R2 and R3**, with the existing tests kept as regression tests.
4. **Fix R4** (`sorted(...)`) so CI is green for the right reasons.
5. **Add a guard RPC/version handshake (D5)** in `doctor`/install.
6. **Document the guard threat model (D2)** in one explicit paragraph.
7. **Hint relative paths in the fileops tool description (D3).**
8. **Update `STATUS.md` (D4)** and the mypy TODO list; fix the Python-version threshold in the
   characterisation tests.
9. **Reduce the two-prompt duplication** on a longer horizon: one engine, one config, `rex rt` as a thin
   front-end.
10. **Add a `docs/review` filename convention** and stick to it (D6).

---

## 9. What I could not verify

- Windows-specific behaviour (I only simulated `nt=True` on Linux). R2 is reasoned from code and the failing
  test, not from a Windows run.
- GUI/`rex ui` and `rex web` (documented as not built).
- Long-running sessions, compaction under real context pressure, and MCP server lifecycles.
- The exact intended threat model for guard auto-apply (D2); the critique is about documentation, not a claim
  that the behaviour is wrong.

---

## 10. Scores (1–10)

| Area | Score | Note |
|---|---|---|
| Structure | 7 | strong packages; two prompt stacks duplicate concerns |
| Code quality | 8 | disciplined, typed where it matters; small real bugs above |
| Architecture | 7 | guard and permissions are excellent; config coherence is weak |
| Testing | 8 | 3902 pass; 1 flaky test + a few env/hygiene failures |
| Security | 8 | correct defaults; one fail-closed bug; D2 needs docs |
| Documentation | 8 | extensive; STATUS drift and config story |
| Packaging | 8 | safe installer; guard image not version-checked |
| **Overall** | **7.5** | **usable now; fix R1/R2/R3/R4 and D1 for a confident 8.5** |

---

## 11. Bottom line

This is a serious, well-tested coding agent with a genuinely good guard design. It runs today in a console and in
an IntelliJ terminal, and the permission model is what I would want by default. It is not yet "one product": two
prompts read two configs and pick two different models, and there are four reproducible defects. Fix those and it
is comfortably production-usable.
