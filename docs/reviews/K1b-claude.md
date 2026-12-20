<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-opus-5-5
Licensed under MIT License
-->

# K1b review - claude-opus-5-5 - 2026-12-12
Diff: 1e6bb89..e3e565e (draft 6b535dd + fix commit e3e565e "KIT: K1b review fixes - ...")
VERDICT: FIX FIRST

Scope: the Sonnet draft `6b535dd KIT-DRAFT: K1b CI workflow, toy proofs, accept.sh, C21 budgets` against plan K1b
(`docs/plans/2026-12-06-rex-cli.md`). The draft is kept; F1-F8 are fixed in `e3e565e`. The verdict is FIX FIRST
only because F9 (verification left open when the job was stopped for the move to Mint) is not done; no known defect
is left. It becomes ACCEPT when F9's runs are green (append a new VERDICT line).

## Findings
F1. kit-cli/tools/accept.sh:55 - a `CNN: code` commit could write `docs/reviews/CNN-claude.md` ending
    `VERDICT: ACCEPT`; check_kit.py let code, tests, review-fix and question commits touch docs/reviews/, and the
    Claude note accepted any reviewer id or the tests writer's id as trailer. The code writer could accept its own step.
    Reproduce: python3 -I kit-cli/tools/selftest_harness.py subjects
    Expected / actual: before the fix: KIT: OK for a code commit writing the verdict; after: RED.
    Fix: check_kit.py: only a `CNN: review - <reviewer>` commit touches docs/reviews/; a note carries its own
    reviewer's trailer (the first note may also carry the tests writer's, the plan-3 fallback); accept.sh also
    refuses when the last commit that changed the Claude note is not `CNN: review - claude` with the Claude trailer.
F2. kit-cli/KIT.sha256 - the list was the 8e0f532 one (gate stubs c00-c24, five .pyc files,
    tests/test_rexlib_rules.py frozen); selftest_kit history and range were RED because of it, and the draft's CI
    hid that as an "expected RED" step.
    Reproduce: python3 -I kit-cli/tools/selftest_kit.py history range
    Expected / actual: before: 6 of 33 history and 2 of 5 range cases FAIL; after: all OK.
    Fix: list rebuilt from the edf7f44 list + check_kit.py --update (plan K2 status note) + --freeze of
    kit-cli/support/toy (the proof fixtures are kit from now on, not only after K2). CI runs history and range plainly.
F3. .github/workflows/rex-cli-kit.yml - not the plan's workflow: Windows and Python 3.13 added (the Windows base gate
    can never be green: no Windows quarantine), check_kit.py missing, selftest_cheats.py and selftest_proof.py missing.
    Reproduce: read the file at 6b535dd
    Fix: Ubuntu + Python 3.12 only; selftests job runs check_rules --selftest, selftest_harness, quarantine --selftest,
    selftest_kit (all cases), selftest_cheats, selftest_proof, selftest_toy, and check_kit.py as a K2 CHECKPOINT
    step (must be RED by history only, never by a kit file line; fails once check_kit.py is OK).
F4. kit-cli/budgets.toml:14 - `[mutants] default_seconds = 900` was read by nothing: the mutation budget of plan 4.4
    was not enforced.
    Reproduce: grep -rn "default_seconds" kit-cli/tools kit-cli/lib  (at 6b535dd: no reader)
    Fix: gate.sh freezes the step budget (`cNN_seconds`, else `default_seconds`) before executor code runs, sums
    the step's `MUTANTS: ... (Ns)` lines and is RED over budget; toy case `budget` (c00_seconds = 0 -> RED).
F5. kit-cli/tools/check_allow.py - plan K1b "G2 allowlist adds py_vision_free and py_vision_free.testing" was not done.
    A plain allowlist entry would open a hole (`py_vision_free.testing.os`, a re-exported `subprocess.run`).
    Fix: both modules on the test allowlist; new kit-cli/tools/check_ext.py walks what they hand out over the
    package source found by the dev venv python (find_spec, never imported): an off-list module or stdlib object
    is RED, an allowed stdlib module is handed to the stdlib walk (`socket.os` RED), not found = RED (fail closed).
    Reproduce: python3 -I kit-cli/tools/selftest_harness.py external
F6. kit-cli/tools/check_kit.py, judge_range.sh - the plan-4.3 subject-vs-files check was incomplete: `docs:` commits
    were RED after the start (the plan allows them), KIT: commits could hold any file, and judge_range.sh marked
    every `CNN: review - <reviewer>` commit RED (so any push with a review note would be RANGE: RED).
    Fix: `docs: <what>` = only docs/ (never docs/reviews/), no step id, one known trailer; a KIT: commit from the
    start on holds only kit-cli/ and the rex-cli-kit workflow; judge_range treats review and docs commits as kit
    check only. BASE: stays K1c-only (RED after the start; documented).
F7. kit-cli/tools/selftest_toy.py - accept.sh refusals for "other branch" and "gate not GREEN" (plan 4.1) were not
    proven. Fix: case accept adds both (proof branch -> refused on branch; a code commit that makes the step check
    fail -> "the gate is not GREEN", with the kit check OK so the gate is the reason).
F8. kit-cli/tools/selftest_proof.py:62 - case "kit: clean synthetic copy" copied the real KIT_START (pin 8e0f532,
    not in the synthetic repo), so it was RED until K2 for a reason outside the case. Fix: the copy gets its own
    `not-started` pin.

F9. (open, verification) - not re-run after the last edits, stopped for the hand-over to Mint:
    (a) selftest_cheats.py: its run before the fix had 2 FAIL (TC01, TC03) caused by the step_gate harness lacking
        MUT_BUDGET; the one-line harness fix is in e3e565e but the full run was stopped before its end;
    (b) selftest_toy.py good + budget: green, but with gate.sh before the last 1-line guard (explicit RED when no
        frozen budget); accept: 9/9 green on the final code;
    (c) planted bug "accept.sh gate check off" (accept_gate): its only run used the old case text, not valid;
    (d) the CI run on GitHub (after the owner's push).
    Reproduce: REX_PY=.venv-test/bin/python python3 -I kit-cli/tools/selftest_cheats.py ; python3 -I
    kit-cli/tools/selftest_toy.py   (each must end OK)

## Results on e3e565e's code (Windows 11, Git Bash, py3.14, REX_PY = .venv-test)
check_rules --selftest OK; quarantine --selftest OK (11 + real list); selftest_harness OK (43); selftest_kit OK
(145 cases: first full run 133 OK + 12 FAIL from the MUT_BUDGET harness gap, then gate/tests_red/history/range
rerun after the fix 52/52 OK); selftest_proof OK (21); selftest_toy OK (good, hollow, survivor, subject, budget,
testsred: 8/8; accept 9/9); check_kit.py: no kit-file RED line, RED by history only (pin 8e0f532, ffea626 trailer,
1e6bb89/6b535dd/e3e565e in the executor range) - expected until K2. Base suite (installer tests etc.): K1c, not run.

## Notes
Planted bugs (scratch copy of the kit), each turned its case FAIL: mutants.py survivor + "killed no mutant" checks
off (each alone leaves hollow RED: two independent nets); check_kit code-commit file rule; gate.sh budget check;
accept.sh branch and verdict checks; check_ext walk; reviews-dir rule; note-trailer rule; KIT: file rule.
C21 budgets sane: reference new python + engine import 0.85-0.91 s, 35.5 MB (Windows, py3.14); `rex rt` ~33 MB.
K1c must still: make the base suite green or quarantine it; K2: re-pin, judge_range.sh in CI, baseline counts.
