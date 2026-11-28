# REVIEW-PROCEDURE.md - independent blind review of the rex repository

Audience: any AI coding agent (any vendor, possibly a small or free model) with a bash shell, on any machine
(for example Linux Mint via opencode). The owner says "read docs/REVIEW-PROCEDURE.md and do it".
Execute the steps in order. Do not skip steps. If a step fails, follow STOP RULES (step 9).

## 1. Rules

1. Read-only. Never modify project files. The only file you create is your report (step 8).
2. No installs into the system, no sudo, no pip into system Python. A throwaway venv outside the clone is allowed
   only if pytest is missing and the README/TESTING docs say pytest is the way.
3. No network except `git clone` / `git fetch`. Never `git push`: the owner pushes.
4. Never print secrets (API keys, tokens, passwords). If you find one, report file:line and mask the value.
5. Fresh context: do NOT read previous reviews before writing yours: `docs/*review*.md`, `docs/reviews/`,
   `docs/REVIEW-*.md`, `review/`. Do not read anything outside the clone (in particular no agent
   transcript, memory or settings folders in the home directory).
6. Trust nobody. Not the README, not the docs, not code comments, not the commit messages. Verify.
7. Work only inside the clone. Quote every path (paths may contain spaces).

## 2. Setup

```bash
export BR="refactor/ai-runtime-rex"
# Use the URL or local path the owner gave you. If you are already inside a clone, skip the clone line.
git clone --branch "$BR" "<REPO_URL_OR_PATH>" rex-review && cd rex-review
# or inside an existing clone:  git fetch origin "$BR" && git checkout "$BR"
git rev-parse --short HEAD; git status --short; uname -a; python3 --version
```
Record in your notes: commit hash, OS, python version, your own model name (and the tool, e.g. opencode).
Expect: clean tree. If the tree is dirty before you started, report it and continue.

## 3. Orientation

```bash
head -150 README.md
cat docs/INDEX.md
git ls-files | wc -l
git ls-files | sed 's|/.*||' | sort | uniq -c | sort -rn | head -20
git ls-files '*.py' | xargs wc -l | sort -rn | head -20
```
Write down: what the product claims to be, the main packages, the 20 biggest files.

## 4. Docs vs code

Take every important claim in README.md and docs/ (commands, flags, file names, features, defaults, limits,
security statements, install steps). For each one find the code that implements it:
```bash
grep -rn "<flag-or-name>" --include="*.py" --include="*.sh" . | head
```
Record: claim | evidence (`file:line`) | ok / stale / false. Check at least 15 claims, mixing README, install docs,
config docs, security docs and CLI flags. Also check that every file path the docs mention exists
(`test -e <path>`) and that every command line shown in the README at least parses (`--help` only; never real
runs that call models or write outside the clone). List stale or false docs explicitly.

## 5. Run the tests

Find the way in README / docs (look for TESTING, `pytest`, `unittest`, `PYTHONPATH`).
```bash
python3 -m pytest --version 2>&1 | head -1
```
If pytest is missing, say so and use what exists (`python3 -m unittest discover`, or a test runner script in the
repo). Run the suite once, with a time limit, and save the output outside the clone:
```bash
timeout 600 <test command> > /tmp/review-tests.log 2>&1; echo "exit=$?"; tail -30 /tmp/review-tests.log
```
Record: command used, passed / failed / skipped / error counts, duration, every failure with its cause
(real bug, environment, permission, missing dependency). Decide environmental causes by reading the test, not by
guessing. Do not edit tests to make them pass.

## 6. Code review

Cover each area with concrete examples (file:line):
- Structure: package layout, duplicated or dead code, circular imports, giant files and functions.
- Quality: error handling, typing, naming, global state, comments that lie.
- Security: secrets in code or git history (`git log -p -S"api_key" | head`), command execution (`subprocess`,
  `shell=True`, `eval`, `exec`), path traversal and symlink handling, file permissions, environment scrubbing,
  network calls, prompt-injection handling, anything that bypasses a permission or sandbox layer.
- Tests quality: behaviour or only mocks, are important paths (permissions, file edits, sandbox) covered, are
  they deterministic.
- Packaging: install/uninstall scripts, file modes, `.gitignore` (is `__pycache__` tracked?), dependencies,
  license headers, versions.

## 7. Verify your own findings

For every finding write the evidence: `file:line` and, where possible, the command and its output.
Re-open each top finding. Remove everything you could not confirm; move doubtful items to
"What I could not verify". If you can spawn sub-agents: give a second agent your top 10 findings (without your
severity opinions) and ask it to confirm or refute each from the code alone; do the same in the other direction
for its findings. Keep only what survives, and note disagreements in the report.

## 8. Report

Write `docs/review-<machine>-<model>-<YYYY-MM-DD>.md` (lowercase, no spaces; machine = hostname, model = your name).
Required layout:
1. Header: date, branch, commit hash, OS, model, tool, scope
2. Summary and verdict (3-6 lines, plain words)
3. Structure (layout, positives, concerns)
4. Code quality (strengths, weaknesses)
5. Architecture (strengths, concerns)
6. Testing (command, counts, failures, quality)
7. Security (strengths, concerns, each with evidence)
8. Documentation (strengths, concerns)
9. Docs vs code: table `claim | evidence | ok/stale/false`, at least 15 rows
10. Packaging
11. Suggested improvements (prioritised, max 10)
12. What I could not verify
13. Scores 1-10 for: structure, quality, architecture, testing, security, docs, packaging; and overall
14. Bottom line (2-3 sentences)

Then commit only that file, with the owner's git identity already configured on that machine
(check `git config user.name; git config user.email`; do not set or change it):
```bash
git add "docs/review-<machine>-<model>-<YYYY-MM-DD>.md" && git commit -m "review: <model> on <machine>"
```
Never run `git push`. Finish by telling the owner: the report path, the commit hash, and "ready to push".

## 9. Stop rules

Stop and report what you ran and what you saw if: the clone or fetch fails; the tests hang more than 10 minutes;
anything asks for sudo, a password or a secret; you are about to touch a file outside the clone; or you are in
doubt. Do not retry a failing step more than once. Do not improvise fixes.
