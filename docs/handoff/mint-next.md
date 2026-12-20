# Next task on Mint (2026-12-12, run 2)

Pull branch rex-cli first. Do NOT write product code and do NOT fix anything: run, read, report.
What changed since run 1 (docs/reviews/K1c-mint-run.md), commit 76a59b8 "KIT: K1c Mint run fixes":
- the kit runner now understands pytest 9 subtests (the 23 "two call records" errors) and no longer counts an
  already-finished helper process as a survivor (the "pids [-15107]" error);
- the selftests now use the dev venv python (.venv-test) by default. Run 1 used the system python3, which has no
  pytest, so every pytest check in the selftests failed; they now stop at once with "no pytest in ..." instead.

Verified on Windows before this note: selftest_cheats.py OK (189 checks) with the fixes; with a python without
pytest it fails exactly the 15 cases of run 1. Verify on Mint (not yet confirmed anywhere after the fix):
selftest_toy.py, selftest_kit.py, the base gate, and the zombie fix (Linux only).

From the repo root, in this order (each command exactly as written):

    git log --oneline -1
    python3 --version
    .venv-test/bin/python -m pytest --version
    export REX_PY="$PWD/.venv-test/bin/python"
    python3 -I kit-cli/tools/selftest_cheats.py > /tmp/k1c-cheats.txt 2>&1; tail -n 1 /tmp/k1c-cheats.txt
    grep '^FAIL' /tmp/k1c-cheats.txt
    python3 -I kit-cli/tools/selftest_toy.py > /tmp/k1c-toy.txt 2>&1; tail -n 1 /tmp/k1c-toy.txt
    grep '^FAIL' /tmp/k1c-toy.txt
    python3 -I kit-cli/tools/selftest_kit.py > /tmp/k1c-kit.txt 2>&1; tail -n 1 /tmp/k1c-kit.txt
    grep '^FAIL' /tmp/k1c-kit.txt
    bash kit-cli/tools/base-gate.sh > /tmp/k1c-base.txt 2>&1; tail -n 3 /tmp/k1c-base.txt
    grep -E '^(RED:|ERROR: runner:|RUN_PYTEST:|JUNIT:)' /tmp/k1c-base.txt

What must show (the expected result):
- selftest_cheats.py: last line "SELFTEST-CHEATS: OK (189 checks)", no FAIL line (it takes about an hour). Its
  new K1c cases include "control: K1c a grandchild that
  already ended ... is no survivor" - on Linux this is the proof of the zombie fix.
- selftest_toy.py: last line "SELFTEST-TOY: OK (16 checks)", no FAIL line.
- selftest_kit.py: last line "SELFTEST: OK (...)", no FAIL line.
- base-gate.sh: a line "BASE: passed=<n>" (expected n = 4599) and last line "BASE: GREEN"; no "ERROR: runner:"
  line. No test of test_permission_rules / test_race_harness / test_review_fixes_webfetch may fail.

Report, in docs/reviews/K1c-mint-run-2.md (LF line endings, not CRLF; check with `file docs/reviews/K1c-mint-run-2.md`,
which must not say "CRLF"):
1. the output of the first three commands (commit, python3 version, pytest version);
2. for each of the three selftests: the last line, and every FAIL line in full (if a FAIL line is longer than one
   screen, its first 400 characters);
3. for base-gate.sh: the "BASE: passed=" line, the last line, and every line of the grep above in full;
4. if anything is not as expected: for every failing test its id and first error line, plus the 30 lines of
   /tmp/k1c-base.txt (or the selftest file) around it. No guesses about causes are needed.

Commit only that file, subject "docs: K1c Mint run 2", trailer "AI-Models: <your model id>", then push.
