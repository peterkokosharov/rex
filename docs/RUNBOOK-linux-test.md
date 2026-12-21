# Runbook: run the rex test suite on Linux and report

Executor: a Claude Code session on a Linux machine, started inside a rex clone. Do the steps in order. Do not skip.
Ignore docs/testing/AGENT-START.md and docs/testing/LINUX-RT-RUNBOOK.md - those are live-gateway tests needing
AI_REX_CONFIG/AI_REX_GATEWAY; this runbook needs no config, no network, no API key (except pip in step 3).
All commands are bash. Run each from the repo root unless it says otherwise. Do NOT fix, edit, commit, push, fetch, pull or clone anything.
Run it as a NORMAL (non-root) user: rex refuses to run as root since step 7l, so the tests fail under root/sudo. Never use sudo. Exception: a throwaway VM where you really must run as root: install the test-only harness first, once, with `.venv-test/bin/python tests/_unelevated/install.py install` (never shipped; normal users need nothing).

Scratch files used below (all in the repo root, all git-ignored or to be left uncommitted): `.venv-test/`,
`pytest-full.log`, `pytest-contract.log`, `line-report.log`, `linux-test-result.txt`.

## Step 1. Check the branch (the owner prepared the clone)

What: confirm you are on branch `refactor/rex-layers`. You never clone, fetch or pull: the owner gets or updates the
clone himself before starting you.
```bash
test -f pyproject.toml && grep -q ai-rex pyproject.toml && echo OK
git rev-parse --abbrev-ref HEAD && git rev-parse --short HEAD && git status --short
```
Expected: `OK`; branch prints `refactor/rex-layers`; a short hash (print it in the report); `git status --short`
prints nothing.
If the branch is not `refactor/rex-layers` or this is not a rex clone: STOP and report the output (the owner fixes the
clone). If status shows modified files, report them and go on (do not clean them).

## Step 2. Check Python

```bash
python3 --version
python3 -c "import sys, venv; assert sys.version_info >= (3, 12); print('OK')"
```
Expected: `Python 3.12.x` or newer, then `OK`.
If not: do NOT install system packages (no sudo, no apt). Write `linux-test-result.txt` with the first line
`BLOCKED: python3 >= 3.12 with venv module missing` plus the `python3 --version` output and the output of
`ls /usr/bin/python3*`, report that, stop.

## Step 3. Create the test venv

`.venv-test` is git-ignored (`.venv*/`). These are exactly the test dependencies the repo uses (TESTING.md section 2,
the CI file .github/workflows/build.yml (py-vision-free must be 1.0.1: the installer tests refuse an older one), and what the Windows reference venv has).
```bash
python3 -m venv .venv-test
.venv-test/bin/python -m pip install pytest==9.0.2 setuptools kikolib==0.3.2 tzdata py-vision-free==1.0.1 mypy cognitive_complexity
.venv-test/bin/python -m pip list 2>/dev/null | grep -i -E "pytest|kikolib|vision|tzdata|setuptools|mypy|cognitive"
```
Expected: pip ends without `ERROR`; the list shows all seven packages (pytest 9.0.2, kikolib 0.3.2).
If not: if `python3 -m venv` fails with "ensurepip is not available", report that (needs the system package
python3-venv, which you must not install), stop. If pip cannot reach PyPI, report the error, stop. If only one optional
package (mypy, cognitive_complexity; NOT py-vision-free, it is required) fails to install, report it and continue.

## Step 4. Run the full suite

Same as CI and Windows: all pytest tests, with `-m 'not live'` applied automatically from pyproject.toml.
Takes up to about 15 minutes. Use a hard timeout of 25 minutes; do not run it in parallel with anything else.
```bash
timeout 1500 .venv-test/bin/python -m pytest -q -rfE -p no:cacheprovider > pytest-full.log 2>&1; echo "exit=$?"
tail -n 5 pytest-full.log
```
Expected: last line like `N passed, M failed, K skipped in 600.00s`. Exit 0 means all passed. A few known failures
are listed in step 7; they are expected.
If not: `exit=124` means the timeout hit; record "TIMEOUT" and the last 20 lines of the log, go on to step 5. If no summary
line appears (crash), record the last 30 lines, go on.

Optional, if you want the project's own wrapper too (also compiles the C++ part if g++ exists; not required):
`.venv-test/bin/python tools/run_tests.py` writes `test-results.txt` (do not commit it).

## Step 5. Run tests/contract alone
```bash
timeout 600 .venv-test/bin/python -m pytest tests/contract -q -rfE -p no:cacheprovider > pytest-contract.log 2>&1; echo "exit=$?"
tail -n 5 pytest-contract.log
```
Expected: a summary line with passed/skipped counts, exit 0.
If not: record exit code, counts and failing test names; go on.

## Step 6. Line report
```bash
.venv-test/bin/python tools/line_report.py > line-report.log 2>&1; echo "exit=$?"
tail -n 15 line-report.log; grep -i total line-report.log
```
Expected: exit 0 and a line containing TOTAL.
If not: record exit code and the last 15 lines; go on.

## Step 7. Write linux-test-result.txt (repo root, never commit it)

Collect the facts:
```bash
uname -a
grep PRETTY_NAME /etc/os-release
.venv-test/bin/python --version
git rev-parse --short HEAD
grep -E "passed|failed|skipped" pytest-full.log | tail -n 1
grep -E "passed|failed|skipped" pytest-contract.log | tail -n 1
grep -E "^(FAILED|ERROR) " pytest-full.log
grep -i total line-report.log
```
For each `FAILED`/`ERROR` test name from the full run, get its error tail (replace NAME with the part after `FAILED `, up
to the first ` - `):
```bash
timeout 300 .venv-test/bin/python -m pytest "NAME" -q -p no:cacheprovider 2>&1 | tail -n 15
```
Then create `linux-test-result.txt` with these sections, in this order:
1. `OS:` uname -a line, and the PRETTY_NAME value
2. `PYTHON:` the venv python version
3. `COMMIT:` the short hash and branch
4. `FULL SUITE:` passed / failed / skipped counts (or TIMEOUT / crash note)
5. `CONTRACT SUITE:` passed / failed / skipped counts
6. `FAILED TESTS:` each test name followed by its last ~15 error lines; write `none` if none
7. `LINE REPORT TOTAL:` the TOTAL line
8. `BASELINE COMPARISON:` list which failures are NEW versus this known Windows baseline.
   Windows baseline: 3 known failures: `test_app_budget::test_caps_and_shims` and two `test_mypy_typed_modules`
   tests. Flaky (may pass or fail by timing): `test_rex_chat::test_engine_that_dies_at_start_says_why`.
   Anything failing here that is not in that list is NEW; anything in the list that passes is "fixed on Linux".

`linux-test-result.txt` must NOT be committed or staged (do not `git add` it).

## Step 8. Final instruction

Do not fix anything. Do not edit any file in the repo (except creating the scratch files above). Do not commit. Do not
push. Print the full content of `linux-test-result.txt` as your final answer and stop. Stop any background process
you started before answering.
