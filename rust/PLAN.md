<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com> -->
<!-- AI models: claude-opus-5-5 -->

# PLAN - rexlib / lib-rex on the kiko Rust kernel (phase A) (KIT-OWNED)

Date 2026-12-05. Status: plan for review, no code. Implementer: GPT-5.4 via OpenCode on the owner's home Linux box,
one step at a time, gate green before every hand-back; Opus reviews (section 6). This is the rexlib part of the
plan `rexlib-kikolib-rust-plan-2026-12-05` (owner's research folder) and of kiko-src `rust/docs/PLAN-LIB.md`, moved
here unchanged in substance except where the owner decisions below say otherwise. Phase B (kikolib on the kernel,
kiko steps S01-S12) stays in kiko-src `rust/lib-kit/` and comes first.

Read on 2026-12-05 (read-only): `rexlib/rexlib` (0.9.0a1, 6,968 lines), `lib_runtime_rex` (440 lines), `native/`
(C++ helper), `ai_runtime_rex/core/native` (loader + `_fallback.py`), `docs/design/2026-12-04-lib-rex.md`,
`docs/design/2026-11-29-rexlib-1.0.md`, tests `tests/test_rexlib_*.py`, kiko-src `rust/include/kiko_kernel.h`
(ABI 1) and `rust/python/kikokernel`.

**Owner decisions 2026-12-05 (override the text below where they differ).**
1. Order: phase B kikolib first (kiko S01-S12), then this phase (R01-R09).
2. rexlib keeps its logic (router, costs, loop, wires, storage) in Python; it takes only transport,
   streaming/cancel/SSE and file search from native code.
3. Publishing on PyPI is NOT decided: R08 prepares packaging, no publish or upload step.
4. rexlib is not a separate thing on GitHub: everything for rexlib-in-Rust lives in the rex repo, folder `rust/`
   (next to `rexlib/`): this plan, `STEPS.md`, `RULES.md`, `HANDOFF.md`, `budgets.toml`, the gates and the
   anti-cheat tools. The kikolib kit stays in kiko-src.
5. Anti-cheat as in the kiko kit: kit paths hash-checked (`rust/KIT.sha256`), the reviewer keeps KIT_BASE outside
   the implementer's repo and runs `check_kit.py --reviewer`; evidence = CI runs of
   `.github/workflows/rex-kernel-gates.yml`; two commits per step (tests RED, then code GREEN); OK lines only via
   `rust/lib/check.sh`.

**Technical decisions of the split (Opus, 2026-12-05).**
* The rex side depends on kiko ONLY through the published C ABI (`include/kiko_kernel.h`, ABI 1) and the ctypes
  wrapper `kikokernel`, at one accepted kiko commit named in `rust/KERNEL.pin` (with the header's sha256). The
  implementer builds it locally with `rust/tools/kernel.sh` from the kiko checkout (`$KIKO`, default
  `../kiko-src`): no copy of kiko code in rex, no commit to kiko from this phase.
* Therefore there is no ABI 1.1 in this plan (the old step S14: `kk_abi_minor`, `kk_sse_parser_new2`). rexlib's SSE
  either uses the ABI 1 kernel events as they are (if the R01 probe shows they match rexlib's goldens) or rexlib's
  own Python parser over kernel lines (`kk_resp_next_line`). If a measured need for a kernel change appears, it is
  a reviewed kiko step and a new pin, never work done from here.
* fs search (grep/glob, replacing the C++ `native/` helper) is rexlib-only, so it does not go into the kiko kernel:
  if R01 says GO it is a small rex-owned crate `rex-fs` in `rust/native/` (std only, C ABI `rust/include/rex_fs.h`
  written by the reviewer after R01, prefix `rf_`, the same kiko rules N1-N16 and the same lint/profile settings).
  This replaces the old "one crate, one .so" line for fs only; transport stays the one kiko kernel.

## 1. Inventory: rexlib (`rexlib/rexlib`, 0.9.0a1) and lib-rex (`lib_runtime_rex`)
| Module (lines) | Decision | Why |
|---|---|---|
| `providers/http.py` (124) stdlib backend | NATIVE via the kiko kernel client (new adapter `providers/kernel_http.py`, R02); stdlib backend stays as fallback | hot path; gains reuse, proxies, idle timeout, cancel, bounded buffers |
| `wire/sse.py` (85) | kernel SSE events (ABI 1) if R01 shows equal results, else Python parser over kernel lines (R03) | per event; rexlib limits 4 MiB/event, 64 MiB/stream, ignores `id`/`retry`, CR-only lines |
| `providers/transport.py`, `openai.py`, `anthropic.py`, `errors.py`, `base.py` | STAY | endpoint and key checks, error mapping: logic; adapter maps `KernelError` -> `ProviderError` |
| `wire/openai_chat.py`, `wire/anthropic_messages.py` | STAY | dict <-> dataclass; Python `json` is C already; FFI would copy each chunk twice |
| `messages.py`, `tools/*`, `loop/*`, `testing.py` | STAY | public types and Python callables (tools run Python code) |
| `gateway/*` (router, costs, audit, config, prices, stream, attempts, keys, presets) | STAY | policy and per-call bookkeeping; one place for fallback rules (no retry inside the kernel for model POSTs, R04) |
| `storage/*` | STAY | stdlib `sqlite3` is already C |
| `container/*` (`rexlib/rexlib/container/probe.py`) | STAY + portability fix in Python (R08) | `/proc` only on Linux; BSD/macOS via `ps -o comm=`; hints only |
| `cli/*` | STAY | terminal code, `select`/`msvcrt`; app tier |
| `lib_runtime_rex/*` | STAY | facade; gains the kernel through rexlib |
| `ai_runtime_rex/core/native` + C++ `native/` (`json_escape`, `json_get_string`, SSE `data:` parse, `grep`, `glob`) | grep/glob -> rex-fs (R05, only if R01 shows >= `fs_speedup_x` against the faster of `_fallback.py` and an optimised pure-stdlib baseline (`os.scandir` walk + `mmap`/`bytes.find`, `rust/support/fs_stdlib_fast.py`); hand-written matcher, no `regex` crate); SSE -> as above; JSON helpers -> DROP (stdlib `json`); C++ library -> DROP after parity (reviewer-approved) | one native language; pure-Python `_fallback.py` stays |

## 2. Architecture
```
 rexlib-py / lib-runtime-rex (pure Python, py3-none-any)
   providers.default_http() -> KernelHttp | StdlibHttp          core.native -> rex-fs | _fallback.py
   wire.sse -> kernel events | Python parser over kernel lines
        |                                                            |
   kikokernel (ctypes wrapper, from the pinned kiko commit)      rex-fs ctypes loader (rex, R05)
        |                                                            |
   libkiko_kernel.so / .dylib (kiko, Rust, ABI 1)               librex_fs.so / .dylib (rex/rust/native, Rust, std only)
```
* **Python side stays stdlib-only.** rexlib imports `kikokernel` lazily inside one loader function in
  `try/except (ImportError, OSError, KernelError)`; `tests/test_rexlib_rules.py` gets exactly that one exception
  (reviewer, after R01).
* **Fallback.** Windows never tries native code (one `sys.platform` check). Unix without the library: pure Python,
  one DEBUG line. ABI mismatch or load error: pure Python + one WARNING naming the reason (never a path with user
  data, never a key). `rexlib.backend_info() -> dict` says which backend runs and why. rexlib reads no environment
  (design R6): `OpenAIChat(..., http_backend=StdlibHttp())` forces the fallback (`kikokernel` itself may read
  `KIKO_KERNEL_LIB`; that is kiko's wrapper, not rexlib).
* **Compatibility tests run against both backends.** Every existing rexlib test that touches a ported area runs
  twice in the gate: backend `stdlib` and backend `kernel`. A difference is a RED gate unless listed in
  `rust/docs/COMPAT.md` with reason and Opus approval.
* **Polling, threads, no callbacks**: native code never calls Python; ctypes `CDLL` (never `PyDLL`) releases the
  GIL during blocking calls.

## 3. Where the code lives, build, packaging, CI
* Kit (this folder, reviewer only): `rust/{README,PLAN,STEPS,RULES,HANDOFF}.md`, `budgets.toml`, `KERNEL.pin`,
  `KIT.sha256`, `tools/` (gate, base gate, kernel build, checkers), `lib/check.sh`, `reviews/`, `include/`,
  `native/clippy.toml`, `.github/workflows/rex-kernel-gates.yml`.
* Implementer: adapters in `rexlib/rexlib/providers/` and `ai_runtime_rex/core/native/`, the bench in
  `rexlib/bench/`, tests in `tests/kernel/` or `tests/test_rexlib_kernel_*.py`, helpers `rust/support/`, goldens
  `rust/data/`, docs `rust/docs/`, packaging tools `rust/tools-lib/`, the crate `rust/native/` (R05), the gates
  `rust/gates/rNN.sh`, CI rows `rust/ci/rex-kernel.yml` (R08; the reviewer installs them as
  `.github/workflows/rex-kernel.yml`). Branch `rust-lib` in rex.
* Build: `cargo build --release` with rustup in the user's home; the kernel from the pin via `kernel.sh`. Wheels:
  rexlib and lib-rex stay `py3-none-any` with an extra `[kernel]` naming `kiko-kernel`; `kiko-kernel` wheels are
  kiko's (its S12); a `rex-fs` wheel (`py3-none-<platform>`) only if R05 was built.
* CI: `rex-kernel-gates.yml` (kit, Linux, the evidence) clones kiko at the pin (repository variable `KIKO_REPO`);
  `rex-kernel.yml` (implementer, R08) adds rows like kiko's `kernel.yml`. Budgets run on Linux only (`/proc`).

## 4. Rules
`rust/RULES.md`: kiko RULES 1-19 and N1-N18/G1 by their shared ids, with what each applies to in rex and from
which step; checkers `rust/tools/check_rules.py` (static, with selftest), `check_kit.py` (kit paths, commit
identity/subject/trailer, reviewer mode), `check_ci.py`, `rust/lib/check.sh` (the only way a gate prints `OK:`).

## 5. Steps with gates
Gate runner: `bash rust/tools/gate.sh RNN` (branch `rust-lib` only): kit check, base gate (pinned kernel builds
and loads; pre-existing rexlib tests; rex-fs fmt/clippy/test/size/symbols if it exists), `check_rules.py`, the
step's "(kit)" checks, `rust/gates/rNN.sh` (one `check` line per id), skip markers in test output, last line
`GATE: GREEN|RED`. The authoritative step text with every check id is `rust/STEPS.md`.

| Step (old kiko id) | Build | Gate asserts |
|---|---|---|
| R01 baseline + probe (S13) | `rexlib/bench/bench.py`; SSE goldens from the real `wire/sse.py`; probe of the ABI 1 kernel | `BENCH` lines twice within spread; `REXLIB-BASELINE.md` with GO/DROP for transport, kernel SSE, fs |
| R02 HTTP backend (S15) | `providers/kernel_http.py`, `default_http()`, `backend_info()` | parity; canary; plain-http-to-remote refused; missing library -> stdlib |
| R03 streaming, cancel, SSE (S16 + S14.1/S14.3) | `iter_lines`, SSE path from R01, idle timeout, Stop closes | streaming tests both; stop -> closed < 1 s; 3x-idle trickle passes, 1.5x silence fails; goldens; limits |
| R04 no hidden retries (S17) | kernel retry = NULL for model calls | router tests both; mock counts = planned attempts |
| R05 fs search (S18; if R01 = GO) | crate `rex-fs` in `rust/native/` per `rex_fs.h`; loader prefers it | goldens; speedup; symlink loop; size cap; free < 1 s; Rust rules |
| R06 lib-rex end to end (S19) | lib-rex e2e (a)-(g) against the mock on both | README example; DB rows equal |
| R07 budgets (S20) | `rust/support/budget.py`, `rust/docs/SIZE.md` | every `BUDGET ... OK`; soak; flake runs |
| R08 packaging + portability (S21) | extras `[kernel]`, `probe.py` BSD/macOS, wheels, `rex-kernel.yml` | two venvs equal; `backend_info()`; wheel tag; installed test; publish grep + CI check (kit) |
| R09 docs + hand-over (S22) | `rust/docs/READING-GUIDE.md`, user guide "native kernel", `COMPAT.md`, `SIZE.md` | `gate.sh R08 --all` GREEN; doc links |
The old S14 (ABI 1.1 SSE in the kiko kernel) is gone: see the technical decisions at the top.

### Budgets (`rust/budgets.toml`, kit-owned; target / RED limit)
| What | Target | RED | How |
|---|---|---|---|
| `import rexlib` with kernel installed | baseline + 5 ms | baseline + 15 ms | `python3 -X importtime` (kernel loads lazily on first call) |
| lib-rex `Runtime` idle RSS | baseline + 4 MB | baseline + 6 MB | R01 vs R07 |
| CPU per 1,000-chunk stream | 50 % of baseline | 80 % (else the port is DROPPED) | `resource.getrusage` |
| grep/glob 50,000 files | 3x faster than fallback | 2x (else R05 is DROPPED) | bench |
| soak 1,000 turns: RSS growth turn 100 -> 1,000 | 2 MB | 4 MB | R07 |
| `librex_fs.so` stripped | 0.5 MB | 1 MB | `stat` (R05) |

## 6. Review points (Opus)
Every step: the implementer hands back with `GATE: GREEN` in CI; Opus judge reads the diff (ACCEPT/REJECT with
reasons; one retry; second REJECT = step split or done by Opus). Deeper reviews (fresh context, code not
conclusions):
1. **after R00** (this kit) - kit self-review: the anti-cheat tools catch planted bugs; pin and kernel build work.
2. **after R01** - go/no-go per port from the measured baseline (DROP is a valid, cheap result); then the reviewer's
   `KIT:` commits (SSE goldens frozen, `kikokernel` rules exception, `rex_fs.h` if GO).
3. **after R04** - streaming, cancel and retry semantics in rexlib (money: duplicate paid calls).
4. **after R09** - phase A release audit (everything since the last tag; owner's rule: no tag without an
   independent Opus audit; Fable optional for the concept) -> tags `rexlib-v0.10.0`, `lib-rex-v0.5.0` (owner).

## 7. Risks
* The pin is PENDING until the kikolib phase is accepted: this phase cannot start earlier (by design).
* CI needs read access to the kiko repository (`KIKO_REPO`, `KIKO_READ_TOKEN` if private): an owner act.
* The ABI 1 SSE parser follows kikolib's rules; if it differs from rexlib's on CR-only lines or limits, rexlib keeps
  its Python parser over kernel lines (`kk_resp_next_line` caps one line at 16 MiB, rexlib's event cap is 4 MiB, so
  the Python side still enforces rexlib's limits).
* rexlib gains may be small (network-bound, models are slow): R01 decides per port; "kernel only for transport" or
  "nothing native" are accepted results.
* A second native library (rex-fs) is only built if R01 shows the speedup; it brings its own packaging (R08).
* Implementer bends budgets or tests, fakes "verified", commits under another name: N14/N17/N18/G1, kit paths +
  sha256, reviewer-held KIT_BASE (`check_kit.py --reviewer`), CI as the only evidence.
