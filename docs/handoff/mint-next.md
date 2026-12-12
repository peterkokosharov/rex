# Next task on Mint (2026-12-12)

Branch rex-cli is pulled. Do NOT write product code yet (C01+ starts after K2).

Task 1 (K1b F9): from the repo root run

    python3 kit-cli/tools/selftest_cheats.py
    python3 kit-cli/tools/selftest_toy.py

Report the last lines of both (they must end OK) and any FAIL with its case id.

Task 2 (K1c input): run the base suite exactly as kit-cli/README.md says
(base gate, --ignore=tests/cli). Report passed/failed/errors counts and, for every
failure: test id, first error line, and a one-line guess of the cause
(environment or real bug). Do not fix anything.

Write the report to docs/reviews/K1c-mint-run.md, commit only that file with
subject "docs: K1c Mint run" and trailer "AI-Models: <your model id>", then push.
