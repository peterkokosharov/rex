<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com> -->
<!-- AI models: claude-opus-5-5 -->

# kit-cli/ - the anti-cheat kit for the rex CLI steps

What this is: the steps' check ids, rules, budgets, gates and anti-cheat tools for building the `rex` CLI (host
interfaces, text UI session, headless runs) in steps C01-C24 on branch `rex-cli`. The plan, the roles and the step
flow are in `docs/plans/2026-12-06-rex-cli.md`; this folder is the machinery that judges each step. It is a copy of
the rexlib kit (folder `rust` of this repository, kept unchanged at 9d20585), with the native-code parts removed and
every phase constant moved into `kit.toml`.

## Read in this order
1. [HANDOFF.md](HANDOFF.md) - for the step writers: first steps, the commits of a step, when to ask, what never to
   do, how the reviewers check, what the checks do not guarantee.
2. [RULES.md](RULES.md) - which rule applies, to what, from when, checked by what.
3. [STEPS.md](STEPS.md) - the check ids of each step (the step text is in the plan, section 5).
4. [kit.toml](kit.toml) - the constants: branch, step range, proof mode, trailers (model ids), kit paths.
5. [budgets.toml](budgets.toml) - every number a gate compares against.
6. [quarantine.toml](quarantine.toml) - the pre-existing rex tests the base gate does not run, with the reason.

## The tools (kit-cli/tools/, kit-cli/lib/)
| Tool | Does |
|---|---|
| `gate.sh CNN` | the gate of one step: branch and step check, kit check, base gate, rules, step gate, skip markers |
| `kitconf.py` | reads `kit.toml`; `branch-check BRANCH STEP` decides where a step may run (used by gate.sh, accept.sh) |
| `check_kit.py` | kit files unchanged (`KIT.sha256`) and the history rules per commit; `--reviewer` = trust anchor |
| `check_rules.py` | static rules N13-N18, R12, G1-G3; `--selftest` |
| `lib/check.sh` | the only way a gate prints `OK: <id>`; whitelisted check commands |
| `run_pytest.py`, `runner_judge.py`, `check_junit.py` | pytest in a child with signed records; the parent judges them (`runner_judge.py`: phases, subtests, exit code) and writes the JUnit file; `check_junit.py` judges that file |
| `mutants.py` | mutation gate (G4): a test must fail on null and wrong-but-plausible mutants |
| `check_allow.py`, `check_reach.py`, `check_weak.py` | G2 allowlist for test files, reach closure, weak-test shapes |
| `check_ext.py` | G2 reach closure for the installed packages on the test allowlist (`py_vision_free`, `py_vision_free.testing`), walked over their source |
| `proctree.py` | a process the tests leave running is RED |
| `base-gate.sh` | the pre-existing rex suite (not `tests/cli/`) through the kit runner, judged from its JUnit XML; deselects the `quarantine.toml` tests of the platform |
| `quarantine.py` | reads and checks `kit-cli/quarantine.toml` (pre-existing tests not run, each with a reason) |
| `accept.sh CNN` | the owner's accept of a step: refuses until K2 pinned the kit, without GREEN gate or Claude `VERDICT: ACCEPT`; else freezes, commits `KIT: CNN accept`, tags |
| `judge_range.sh` | CI: judges every commit of a push |
| `selftest_kit.py`, `selftest_cheats.py`, `selftest_rt6/7/8.py`, `selftest_proof.py` | the kit's own tests |
| `selftest_toy.py` | K1b proofs with the toy step C00 (fixtures in `support/toy/`, frozen in `KIT.sha256`) through the real gate.sh and accept.sh: GREEN, hollow test RED, surviving mutant RED, subject rule RED, mutation budget RED, accept refusals (branch, RED gate, note) and accept |
| `selftest_harness.py` | planted bugs for the harness weakenings of 8e0f532/ffea626 (deselect budget, venv python, constants, KIT: trailer, quarantine) and the K1b rules (review-note writer, `docs:` and `KIT:` files, `py_vision_free` reach) |

## Known limits
Size: kit tools over 500 lines come from the reviewed rexlib kit and are not split now (splitting risks the gate);
none may grow past its count below.

| File | Lines |
|---|---|
| `tools/check_rules.py` | 860 (K1a 840; +20 in the K1c repair: quarantine count, planted bugs) |
| `tools/selftest_kit.py` | 643 (the K1a count was written as 635; the file has had 643 lines since 96abc11) |

Other limits: HANDOFF.md section 7 (what the checks do not guarantee), including the limits of this copy (static
shadowing guard only, PATH on Windows Git Bash, accept not yet run on the real branch).
