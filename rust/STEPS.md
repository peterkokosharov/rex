<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com> -->
<!-- AI models: claude-opus-5-5 -->

# STEPS R01-R09 (KIT-OWNED)

Plan: `rust/PLAN.md`. Paths are relative to the rex checkout root. `$KIKO` = the kiko checkout (default
`../kiko-src` next to rex), used read-only and only through `rust/tools/kernel.sh`. Gate:
`bash rust/tools/gate.sh RNN` (it runs only on branch `rust-lib`). These steps are the old kiko-kit steps S13-S22
without the ABI 1.1 step (old S14): R01 = S13, R02 = S15, R03 = S16 (+ the rexlib SSE goldens of old S14),
R04 = S17, R05 = S18, R06 = S19, R07 = S20, R08 = S21, R09 = S22.

## Rules for every step
1. **Two commits per step, in this order.** `RNN: tests - <what>`: the tests and `rust/gates/rNN.sh`, no product
   code; the gate MUST be RED at this commit (the CI run asserts it and succeeds only then). Then `RNN: code - <what>`: the code
   and the `rust/docs/WORKLOG.md` line; gate GREEN (more `RNN: code` commits until CI is green). A reviewer finding:
   `RNN: review fix - <finding id> <what>` (the id must be in `rust/reviews/RNN-*.md`). Questions:
   `RNN: question N`. No other subject form; no merge commits; author AND committer
   `Peter Kokosharov <peter.kokosharov@gmail.com>`; trailer line `AI-Models: openai/gpt-5.4` in every commit message.
   Files per kind (checked per commit): `RNN: tests` touches only `tests/`, `rust/support/`, `rust/data/`,
   `rust/gates/`; `RNN: question N` only `rust/questions/`; `RNN: code` nothing in those four folders;
   `RNN: review fix` anything that is not kit; an empty tests commit is RED. Never add or remove a line in a test file that existed before the
   step: new tests go into new files (N17). At ACCEPT the reviewer freezes every file your step added under
   `tests/`, `rust/support/` and `rust/data/` (and the gate script).
2. **`rust/gates/rNN.sh`** is exactly the G1 grammar (`rust/RULES.md`): the shebang, its comment block,
   `set -euo pipefail`, `cd "$(git rev-parse --show-toplevel)"`, `source rust/lib/check.sh`, one line
   `check RNN.k -- <command>` per check id `[RNN.k]` below that is not marked "(kit)", then `check_done`; nothing
   else (no echo, printf, variables, quotes, pipes, functions). A command is only
   `python3 -m pytest -q FILE::NAME...` with FILE a test file OF THAT CHECK ID (`tests/**/test_rNN_k.py`,
   `tests/**/test_rNN_k_*.py`, `rust/support/**/test_rNN_k.py`, `rust/support/**/test_rNN_k_*.py`) and NAME a
   top-level test function in it, `cargo test --test rNN_k[_*]` (`rust/native/tests/rNN_k*.rs`) with allowed
   arguments, or `bash rust/gates/gNN.sh` (the reviewer's script of the step, if it wrote one; no arguments)
   (RULES.md G1), e.g. `check R01.1 -- python3 -m pytest -q tests/kernel/test_r01_1_bench.py::test_bench_twice`;
   only the named tests may run, and a check that passes no test is RED. The kit judges pytest from signed records
   of its own runner (`rust/tools/run_pytest.py`), never from a file or exit code a test could set; a test that
   ends the process early is RED. Only `check` prints OK lines, signed with a per-run token that only `gate.sh` knows. Ids marked
   "(kit)" are run by `gate.sh` itself. `rNN.sh` is written in `RNN: tests` and changed later only in `RNN: review fix`
   commits (never in `RNN: code`, never in a commit of another step). Gate scripts run from the rex root with
   `rust/run/kernel.env` exported (`KIKO_KERNEL_LIB`, `REX_KERNEL_PY`); the kit puts the repo root and
   `REX_KERNEL_PY` on pytest's `pythonpath`, so tests `import kikokernel` directly.
3. **Evidence is CI, not your logs.** Every push to `rust-lib` runs `.github/workflows/rex-kernel-gates.yml` (kit):
   the gate of the step named in the newest commit subject, from the trusted KIT_BASE copy of the kit, on Linux,
   against the pinned kiko commit. Your
   `rust/run/` logs are for you; the reviewer never trusts them. Never write "verified", "passed" or "GREEN"
   anywhere unless the gate printed it in that run.
4. New Python tests are pytest files run by the kit with the dev venv (`.venv-test`, TESTING.md); N12's
   `-X dev -W error` strictness goes into the test itself (`warnings.simplefilter("error")` in a fixture). "Both
   backends" = every such test runs once with the stdlib HTTP backend and once with the kernel backend (a
   parametrized fixture `backend` in your new test files, `@pytest.fixture(params=[...])` + `request.param`; no
   conftest.py is added or changed, G2). Test files follow the G2 allowlist (`rust/RULES.md`, `check_allow.py`) and
   declare `KIT_COVERS = ("path/product.py::function", ...)`: on the code commit each check line must also fail on
   null mutants of those functions (G4, mutation gate), so every named test must assert on what they return or do.
   Budgets only from
   `rust/budgets.toml` (stdlib `tomllib`), never a number limit in a script (N14). `SKIPPED:` lines only as
   `budgets.toml [skips]` allows (all empty). Any skip/xfail/ignore marker in test output makes the gate RED (N18).
5. **Your files**: helpers (mock routes, generators, small scripts) in `rust/support/`; generated goldens (from
   the REAL Python code, by a script in `rust/support/`) in `rust/data/` (the reviewer freezes them at ACCEPT);
   your docs in `rust/docs/` (`WORKLOG.md`, `REXLIB-BASELINE.md`, `COMPAT.md`, `SIZE.md`, `READING-GUIDE.md`);
   packaging tools in `rust/tools-lib/`; the crate `rex-fs` in `rust/native/` (R05 only). New rex tests:
   `tests/kernel/test_rNN_k_*.py` (one file or more per check id `[RNN.k]`; a pre-existing test that must pass on
   the kernel backend is run from such a test in a subprocess, and import-time behaviour is tested in a
   subprocess too - started by a helper in `rust/support/` that the test calls, since test files may not import
   `subprocess`, `os`, `sys`, `threading` (G2 allowlist); helpers and product code may not use reflection (`gc`,
   `ctypes`, `importlib`, `sys.modules`, frames, dunders, computed `getattr`; G2). A process a test starts must
   be gone when the test process ends (a survivor is RED). The mock upstream is the pinned kiko
   `rust/tests/mock_upstream.py` (`$REX_KERNEL_PY/../tests/`, with kiko's `tests/support/mock_lib.py` routes such
   as `/mock/stats` at the pin); extend it only by importing it from `rust/support/mock_rex.py`, which prints the
   same `listening on HOST:PORT` line. Kit paths (`rust/tools/`,
   `rust/lib/`, `rust/reviews/`, `rust/include/`, the `rust/*.md`, `budgets.toml`, `KERNEL.pin`,
   `native/clippy.toml`, `baseline-counts.json`, `tests/test_rexlib_rules.py`, all of `.github/`, every
   pre-existing test file frozen in the `KIT: rust-lib start` commit): never edit, never add.
6. **Network**: each step lists the extra hosts it may reach. Always allowed: loopback, the model endpoint of your
   agent, `github.com` (git push of `rust-lib` only), for cargo `crates.io`, `index.crates.io`, `static.crates.io`
   (building the pinned kernel), and `pypi.org`, `files.pythonhosted.org` for the dev venv only. Anything else =
   question file (HANDOFF.md section 3). Never fetch, pull or commit in `$KIKO`.
7. The kiko kernel is never changed from here. Need a kernel change? Question file; the reviewer decides (a kiko
   step, then a new pin). No `build.rs`, no `.cargo/` folder, no toolchain file.

"Review" = stop after the push and wait for the reviewer (HANDOFF.md section 5).

## R01 rexlib baseline and kernel probe
Network: no extra host.
Build: `rexlib/bench/bench.py` (stdlib): pure-Python rexlib vs mock: `import rexlib` ms, lib-rex `Runtime` idle
RSS, first-chunk latency, CPU per `[runs] bench_chunks`-chunk stream, soak `[runs] soak_turns` turns, grep/glob on
a generated `[runs] bench_files`-file tree (`_fallback.py` vs the C++ `native/` helper, which stands in for a Rust
port). Kernel side for the GO/DROP numbers: the pinned `kikokernel.Client` (`kk_http_send` + `kk_resp_next_line`
and `kk_resp_next_event`) on the same mock. SSE probe: `rust/support/make_golden_sse.py` writes
`rust/data/sse_rexlib.json` from the REAL `rexlib/rexlib/wire/sse.py` (LF, CRLF, CR-only lines, `id:`/`retry:`
fields, comments, an event > 4 MiB, a stream > 64 MiB, multi-byte UTF-8 split across reads); `rust/support/
sse_probe.py` replays every case through the pinned kernel (`kk_resp_next_event` via the mock, and rexlib's
Python parser over `kk_resp_next_line`) and prints `SSEDIFF <case> <path> equal|differs`.
`rust/docs/REXLIB-BASELINE.md`: the numbers and one GO/DROP for each of three ports: (1) HTTP transport + line
streaming (by `[a] cpu_per_1000_chunks_ratio`), (2) kernel SSE events (GO only if every SSEDIFF of
`kk_resp_next_event` is `equal`, or the only differences are limits the Python adapter enforces before handing an
event on, each named), else rexlib parses SSE in Python over kernel lines, (3) fs search (by `[a] fs_speedup_x`,
measured against the BEST pure-stdlib baseline, not only today's `_fallback.py`: `rust/support/fs_stdlib_fast.py`
walks with `os.scandir` and searches literal patterns with `mmap` / `bytes.find` (no per-line regex); the bench
prints `BENCH fs_fallback_ms`, `BENCH fs_stdlib_fast_ms` and `BENCH fs_native_ms`, and fs_speedup_x = the faster of
the two Python times / native time. If the optimised stdlib version alone is good enough, port 3 = DROP and rex
keeps Python).
rexlib logic (router, costs, loop, wires, storage) stays Python: no GO/DROP row for it.
Checks (`rust/gates/r01.sh`):
- [R01.1] bench prints `BENCH <name> <value> <unit>` lines; two runs within `[bench] max_spread_pct`
- [R01.2] `rust/docs/REXLIB-BASELINE.md` has a number for every `[a]` key and one GO/DROP per port (three rows);
  the fs row names both Python times (fallback and `fs_stdlib_fast.py`) and uses the faster one
- [R01.3] `rust/data/sse_rexlib.json` is regenerated byte-equal from the real `wire/sse.py` by the support script,
  and the probe prints one `SSEDIFF` line per case and path
Review A (go/no-go per port) after R01. The reviewer then, in `KIT:` commits: freezes `rust/data/sse_rexlib.json`;
adds the `kikokernel` lazy-import exception to `tests/test_rexlib_rules.py` (only inside the loader function of
`rexlib/rexlib/providers/kernel_http.py`); if fs = GO, writes `rust/include/rex_fs.h` (prefix `rf_`, typed
handles, `*_idle_ms`/`*_total_ms` names). R02 starts only after those commits exist.

## R02 rexlib HTTP backend
Network: no extra host.
Build: `rexlib/rexlib/providers/kernel_http.py` (lazy `import kikokernel` inside one loader function, in
`try/except (ImportError, OSError, kikokernel.KernelError)`), `default_http()` picks kernel if it loads else
stdlib, `rexlib.backend_info() -> dict` (which backend and why), `KernelError` -> `ProviderError`;
endpoint/credential checks stay in `transport.py`. rexlib reads no environment (design R6):
`http_backend=StdlibHttp()` forces the fallback. Windows never tries the kernel.
Checks (`rust/gates/r02.sh`):
- [R02.1] all `tests/test_rexlib_*` that touch providers/transport GREEN with both backends, same pass list
- [R02.2] canary key `test-key-canary-0001` and the query string never in any error message (both backends)
- [R02.3] plain http to a non-loopback host refused before any byte (both backends)
- [R02.4] the kernel library missing -> stdlib backend, `backend_info()` says why, one DEBUG log line, no WARNING

## R03 streaming, cancel, SSE
Network: no extra host.
Build: `iter_lines` over `kk_resp_next_line`; SSE by the path the R01 review chose (kernel events, or rexlib's
Python parser over kernel lines); rexlib limits (4 MiB per event, 64 MiB per stream, `id`/`retry` ignored,
CR-only lines) hold on both paths; read timeout -> the kernel's idle timeout (`kk_http_req.timeout_ms` is an idle
timeout, ABI 1); loop `Stop` / `run_timeout` frees (closes) the response.
Checks (`rust/gates/r03.sh`):
- [R03.1] `test_rexlib_streaming`, `test_rexlib_loop_streaming`, `test_rexlib_gateway_stream` GREEN both backends
- [R03.2] stop after 2 chunks -> mock connection closed < 1 s (`/mock/stats`)
- [R03.3] trickle stream 3x the idle limit with data every 0.2x completes; silence 1.5x the idle limit fails
  with a timeout error (both backends)
- [R03.4] every case of the frozen `rust/data/sse_rexlib.json` through the kernel backend equals the golden
- [R03.5] an event > 4 MiB and a stream > 64 MiB fail exactly as rexlib's Python path fails, on both backends

## R04 no hidden retries
Network: no extra host.
Build: kernel retry = NULL (one try) for every model call; the router keeps the fallback policy (N10 is the
kernel's rule; here: no retry anywhere but the router).
Checks (`rust/gates/r04.sh`):
- [R04.1] router tests GREEN both backends
- [R04.2] mock request counts after 500 / timeout / drop / 429 scenarios equal the router's planned attempts
Review B (streaming, cancel, retry money) after R04.

## R05 fs search in rex-fs (only if the R01 review said GO)
Network: no extra host (std only; `[native] allowed_crates` is empty).
Build: crate `rex-fs` in `rust/native/` (cdylib `librex_fs.so`/`.dylib`; `Cargo.toml` yours, its
`[lints*]`/`[profile.release]` part copied exactly from `rust/tools/cargo-protected.toml`), C ABI exactly as the
reviewer's `rust/include/rex_fs.h`: iterator handles for glob and grep, max results/depth/file size, deadline
`*_total_ms`, no symlink loops, cancel on free; `guard`/`catch_unwind` on every export (N1), `src/limits.rs`
(N5), `src/platform.rs` (N16), unsafe only in `src/ffi/`. No `regex` crate: grep is a hand-written matcher for
literal patterns (no regex metacharacter, i.e. Python `re.escape(p) == p`); every other pattern goes to
`_fallback.grep` (Python `re`); glob = hand-written `fnmatch` (`*`, `?`, `[...]`). `ai_runtime_rex/core/native`
prefers rex-fs, else `_fallback.py` (typed ctypes `POINTER`s, no `c_void_p`, N11). The C++ `native/` helper and
its loader code go only after parity, by a question file the reviewer answers (pre-existing tests are never
deleted, N17). If the R01 review said DROP: `r05.sh` has `check` lines that prove `REXLIB-BASELINE.md` shows DROP
for fs and that `rust/native/Cargo.toml` does not exist; nothing else is built.
Checks (`rust/gates/r05.sh`):
- [R05.1] fs goldens (from the real `_fallback.grep/glob` on a fixture tree; literal and regex patterns) equal
- [R05.2] speedup >= `[a] fs_speedup_x` red (literal patterns)
- [R05.3] symlink loop fixture terminates; a 1 GB sparse file is skipped by the size cap
- [R05.4] free mid-iteration stops the walk < 1 s
- [R05.5] (kit) `check_rules.py --step R05` prints `RULES: OK` (the Rust rules are active from here)

## R06 lib-rex end to end
Network: no extra host.
Checks (`rust/gates/r06.sh`):
- [R06.1] lib-rex e2e (a)-(g) of `docs/design/2026-12-04-lib-rex.md` GREEN on both backends
- [R06.2] the README five-line example run literally on both; storage rows equal

## R07 budgets
Network: no extra host.
Build: `rust/support/budget.py` (reads `rust/budgets.toml`, prints `BUDGET <name> <value> <red> OK|OVER`);
`rust/docs/SIZE.md` with the measured numbers.
Checks (`rust/gates/r07.sh`):
- [R07.1] every `[a]` budget prints `BUDGET ... OK` against `REXLIB-BASELINE.md`
- [R07.2] soak `[runs] soak_turns` turns within budget; every gate `r01..r06` run `[runs] flake_repeats` times GREEN

## R08 packaging + portability
Network: `pypi.org`, `files.pythonhosted.org` for DOWNLOADS into dev venvs only; never an upload.
Build: extras `[kernel]` for `rexlib-py` and `lib-runtime-rex` (they name the `kiko-kernel` distribution); the
`kiko-kernel` wheel for the tests is built from the PINNED kiko commit by kiko's own `tools-lib/build_wheel.py`
into `rust/run/` (never committed); if rex-fs exists, its wheel by `rust/tools-lib/build_wheel.py` (stdlib
`zipfile`, `py3-none-<platform>`); `rexlib/rexlib/container/probe.py` BSD/macOS via `ps -o comm=`; Windows
untouched; the rexlib wheel stays `py3-none-any`; CI rows proposed as `rust/ci/rex-kernel.yml` (yours; all of
`.github/` is kit and your token cannot push workflow files: the reviewer installs it as
`.github/workflows/rex-kernel.yml` in the R08 ACCEPT `KIT:` commit). NEVER upload to PyPI or any index (owner has
not decided); no `twine`, no token, no publish.
Checks (`rust/gates/r08.sh`):
- [R08.1] two fresh venvs (with / without the `kiko-kernel` wheel), one prompt against the mock: equal output
- [R08.2] `rexlib.backend_info()` names the right backend in both
- [R08.3] the built rexlib wheel tag is `py3-none-any`; `REXLIB_TEST_INSTALLED=1` run of
  `tests/test_rexlib_installed.py` GREEN in the venv with the kernel
- [R08.4] (kit) `grep -rniE 'twine|pypi-publish|PYPI|repository-url' rust/tools-lib rust/ci/rex-kernel.yml`
  finds nothing
- [R08.5] (kit) `check_ci.py rust/ci/rex-kernel.yml`: no `continue-on-error`, no `|| true` / `|| :`, no
  `if:` except `if: always()` / `if: failure()`, no test filters, runs `pytest` (and `cargo test` if rex-fs exists)

## R09 docs + hand-over
Network: no extra host.
Build: `rust/docs/READING-GUIDE.md` (how the pieces fit, for the owner); user-guide section "native kernel" in
`docs/REX-USER-GUIDE.md` (kikolib kernel reused by rexlib, how to install, how to force stdlib); `rust/docs/
COMPAT.md` final; `rust/docs/SIZE.md`.
Checks (`rust/gates/r09.sh`):
- [R09.1] (kit) `bash rust/tools/gate.sh R08 --all` GREEN (every earlier gate replayed; gate.sh runs it itself)
- [R09.2] every doc link in the new and changed docs resolves to a file
Review C (phase A release audit) after R09; tags `rexlib-v0.10.0`, `lib-rex-v0.5.0` only by the owner.
