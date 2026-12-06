<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com> -->
<!-- AI models: claude-opus-5-5 -->

# rust/ - rexlib on the kiko Rust kernel (the rexlib phase kit)

What this is: the plan, steps, rules, budgets, gates and anti-cheat tools for giving rexlib and lib-rex native
transport, streaming and (if it pays) file search, while their logic stays readable Python. It is the second phase
of the Rust work: phase B (kikolib on the kiko kernel, steps S01-S12) lives in kiko-src `rust/lib-kit/`; this
phase (R01-R09) lives here, next to `rexlib/`. Nothing in this folder is code yet: an implementer (GPT-5.4) writes
the code step by step on branch `rust-lib` of rex, an Opus reviewer accepts each step.

## Read in this order
1. [HANDOFF.md](HANDOFF.md) - for the implementer: first steps, two commits per step, when to ask, what never to do,
   how the reviewer checks.
2. [PLAN.md](PLAN.md) - decisions (owner + technical), inventory (what goes native, what stays Python),
   architecture, budgets, review points, risks.
3. [STEPS.md](STEPS.md) - R01-R09 with their check ids; the authoritative step text.
4. [RULES.md](RULES.md) - which shared rule (kiko RULES 1-19, N1-N18, G1) applies here, to what, from when.
5. [budgets.toml](budgets.toml) - every number a gate compares against.

## Phases
| Phase | Where | Steps | Starts when |
|---|---|---|---|
| B: kikolib on the kernel | kiko-src `rust/lib-kit/` | S01-S12 | now |
| A: rexlib / lib-rex on the kernel | here | R01-R09 | the reviewer pins the accepted kiko commit in [KERNEL.pin](KERNEL.pin) |

## Where the code will live
- The kernel stays in kiko (one crate, ABI 1). Rex uses it only through its C ABI and the `kikokernel` ctypes
  wrapper of the pinned kiko commit; [tools/kernel.sh](tools/kernel.sh) builds it locally from the kiko checkout
  (`$KIKO`, default `../kiko-src`) into `rust/run/` (git-ignored) and checks the header sha256.
- rexlib adapters: `rexlib/rexlib/providers/kernel_http.py` (R02-R04), `ai_runtime_rex/core/native/` (R05).
- Optional rex-owned crate `rex-fs` (grep/glob) in `rust/native/`, only if R01 shows it is worth it; its C header
  `rust/include/rex_fs.h` is written by the reviewer.
- Tests: `tests/kernel/` or `tests/test_rexlib_kernel_*.py`; helpers `rust/support/`; goldens `rust/data/`;
  implementer docs `rust/docs/`; gates `rust/gates/rNN.sh`; packaging tools `rust/tools-lib/`.
- Branch for the implementer: `rust-lib` in rex (created by the reviewer, first commit `KIT: rust-lib start`).

## How the reviewer checks
- Kit integrity: `python3 -I rust/tools/check_kit.py` (implementer, every gate) and, as the trust anchor,
  `git show $KIT_BASE:rust/tools/check_kit.py > ck.py && python3 -I ck.py --reviewer $KIT_BASE --repo . --head origin/rust-lib`
  (KIT_BASE = the reviewer's `KIT: rust-lib start` commit on branch `rust-lib`, later each
  reviewer `KIT:` commit, each tagged `rex-kit-<sha12>`; CI runs the scripts of the newest such tag against the
  pushed tree; HANDOFF.md section 5; limits in HANDOFF.md section 7).
- Rules: `python3 -I rust/tools/check_rules.py --selftest` and `--step RNN`; gate scripts follow the G1 grammar
  (`rust/RULES.md`), test files that existed before a step are never changed (N17), every file a step adds under
  `tests/`, `rust/support/`, `rust/data/` is frozen at its ACCEPT (`check_kit.py --freeze`). Test files follow an
  ALLOWLIST and helper/product code a no-reflection list (G2, `tools/check_allow.py`); on a code commit every
  pytest check line must also fail on null mutants of the product functions its tests name in `KIT_COVERS`
  (G4 mutation gate, `tools/mutants.py`); a process the tests leave running is RED (`tools/proctree.py`).
- Gate: `bash rust/tools/gate.sh RNN` (kit check, base gate, rules, step gate, skip markers). Evidence is only the
  CI run of `.github/workflows/rex-kernel-gates.yml` for each commit, always successful (for `RNN: tests` the
  workflow asserts the gate was RED), plus reviewer mode and reading the diff. Kit self-test:
  `python3 -I rust/tools/selftest_kit.py` and `python3 -I rust/tools/selftest_cheats.py` (every red-team break
  of 2026-12-05/06, red-teams 5, 6 and 7 included (`tools/selftest_rt6.py`, `tools/selftest_rt7.py`,
  `tools/selftest_rt8.py`), stays RED).
- Verdicts go to [reviews/](reviews/README.md); accepted gates are frozen in `KIT.sha256`.
