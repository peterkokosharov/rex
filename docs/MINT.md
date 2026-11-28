# MINT.md - Linux Mint 22.3 test runbook for ai-rex (rex)

Audience: an AI coding agent with a bash shell, on the owner's Linux Mint 22.3 laptop.
Execute the steps in order. After each step compare the result with "Expect". If it does not match, STOP and
report (see STOP RULES). Do not improvise, do not skip steps, do not "fix" things not described here.

## 0. Variables (set once, in every new shell)

```bash
export REPO="/home/peterk/Documents/Default Project/rex"
export BR="refactor/ai-runtime-rex"
test -d "$REPO/.git" && echo REPO_OK || echo REPO_MISSING
```
Expect: `REPO_OK`. If the path differs, find the repo with `ls -d ~/Documents/*/rex` and use that, quoted always.

## 1. Safety rules (apply to every step)

1. Never delete anything you have not first listed (`ls -la`) and shown in your report.
2. For each wrapper in `~/.local/bin`, `cat` it and delete it only if its content mentions `ai-rex` or `runtime`.
3. Never touch kiko's own files, config or database (anything under a `kiko` name). kiko must keep running.
4. Never use sudo. If a step seems to need it, STOP.
5. Never push, pull secrets, or print API keys. Never run `git push`.
6. Quote every path: the repo path contains a space. Always `"$REPO"`.
7. No pip, no venv, no installs. Python stdlib only.

STOP RULES: on any unexpected output, a failing command, a missing file, or a doubt, stop, write what you ran and
what you saw, and ask the owner. Do not retry more than once.

## 2. Clean old traces

2.1 If the repo already has the uninstaller, prefer it:
```bash
ls "$REPO/uninstall.sh" 2>&1
```
If it exists: read it (`cat`), then `cd "$REPO" && sh uninstall.sh`, show its output, and continue with 2.2 to
list what is still left. If it does not exist: do 2.2 - 2.4 by hand.

2.2 List the old traces (read-only):
```bash
ls -la ~/.config/ai-rex ~/.cache/ai-rex ~/.local/share/ai-rex ~/.local/state/ai-rex ~/.ai-rex 2>&1
ls -la ~/.local/bin/ai-rex ~/.local/bin/ai-rex-acp ~/.local/bin/rx 2>&1
for f in ~/.local/bin/ai-rex ~/.local/bin/ai-rex-acp ~/.local/bin/rx; do echo "== $f"; cat "$f" 2>&1 | head -20; done
docker images 2>&1 | grep -i -E "ai-rex|runtime/guard" || echo "no docker images (or no docker)"
```
Expect: a list; "No such file" for missing items is fine. Docker images are only LISTED, never removed.
Put the whole listing in the report.

2.3 Back up the old config (if it exists):
```bash
test -f ~/.config/ai-rex/config.yaml && cp -p ~/.config/ai-rex/config.yaml ~/ai-rex-old-config-backup.yaml
ls -la ~/ai-rex-old-config-backup.yaml
```
Expect: the backup file exists (or the old config did not exist; say so).

2.4 Delete, only what 2.2 showed and only after the backup exists:
```bash
rm -rf ~/.config/ai-rex ~/.cache/ai-rex ~/.local/share/ai-rex ~/.local/state/ai-rex ~/.ai-rex
```
Wrappers: for each of `ai-rex`, `ai-rex-acp`, `rx` in `~/.local/bin`, delete (`rm -f`) only if step 2.2 showed
its content references `ai-rex` or `runtime`. If `rx` is something else, leave it and report it.
Verify: rerun the listing of 2.2. Expect: nothing left except what you deliberately kept.

## 3. Update the repo

```bash
cd "$REPO" && git status --short | head
git fetch && git checkout "$BR" && git pull && git log --oneline -1
```
Expect: checkout succeeds and a one-line log. If git status shows local changes that block the checkout, STOP.
(The owner allows fetch/pull here on the Linux machine; never push.) Record the commit hash.

## 4. Run the tests

```bash
cd "$REPO"
python3 --version
python3 -m pytest --version 2>&1 | head -1
ls ~/.cache/uv/archive-v0/*/bin/pytest 2>&1 | head -3
```
Pick a runner: `python3 -m pytest` if it works, else the first uv-cache `pytest` path. Then:
```bash
cd "$REPO" && PYTHONPATH="vendor:." python3 -m pytest tests/test_terminal_safety.py -q 2>&1 | tail -15
# or: PYTHONPATH="vendor:." "<uv-cache>/bin/pytest" tests/test_terminal_safety.py -q
```
Expect: all passed, 0 failed. Then (optional, report only) run the whole suite with `-q -x` and note the result.
If a test fails, STOP and report the full failure output.

## 5. Config

```bash
cd "$REPO"
test -f rex.config || cp rex.config.example rex.config
grep -n -A4 "^\[backend.kiko\]" rex.config
curl -s -m 3 http://127.0.0.1:4000/v1/models | head -c 300; echo
python3 -P -m runtime --show-config
```
Expect: `[backend.kiko]` has `base_url = http://127.0.0.1:4000/v1`; curl lists models (kiko running); `--show-config`
shows backend kiko and that base URL, and keys only as "set"/"missing". If curl returns nothing, kiko is not
running: STOP and tell the owner (do not start or modify kiko). Alternative to editing the file: add
`--base-url http://127.0.0.1:4000/v1` to every command below. Never write a key into rex.config.

## 6. Terminal test (automatic part)

```bash
cd "$REPO"
stty -a > /tmp/before.txt
python3 -P -m runtime -i "list files and run git status"
echo "exit=$?"
```
Expect: a sensible answer, a tool call for git status, exit=0, no traceback, no garbled lines.

Pipe test (broken pipe must be quiet):
```bash
python3 -P -m runtime -i "count 1..500 one per line" | head -3; echo "exit=${PIPESTATUS[0]} head=${PIPESTATUS[1]}"
```
Expect: exactly 3 lines of numbers, no "Traceback", no "BrokenPipeError" text. Note the exit codes in the report.
(If you use `sh` instead of bash, PIPESTATUS does not exist: run it under `bash -c '...'`.)

Terminal state unchanged:
```bash
stty -a | diff /tmp/before.txt - && echo STTY_SAME
```
Expect: empty diff and `STTY_SAME`. If it differs, report the diff.

If kiko is slow, add `--no-stream` once to see whether streaming is the problem; report both results.

## 7. Terminal test (HUMAN part - you cannot do this)

Ask the owner (one message, short) to do this by hand, first in GNOME Terminal, then in the IntelliJ terminal, in
`"$REPO"`: start `python3 -P -m runtime`, then
(a) type two prompts, press Up arrow: history must come back;
(b) type a very long line (longer than the window), edit it with Left/Backspace: no overlapping text;
(c) send a prompt, press Ctrl+C during the answer: back to the prompt, no traceback;
(d) press Ctrl+D at the empty prompt: clean exit, shell prompt normal (try `echo test`).
Ask the owner to report per terminal: OK / what broke. Wait for the answer; record it verbatim.

If something is broken, capture a session for the developer:
```bash
script -q /tmp/rex.log python3 -P -m runtime
```
(the owner reproduces the problem inside it, then exits; keep `/tmp/rex.log`, do not paste it whole, do not
include secrets).

## 7b. Regression check: git in the guard, Ctrl+C then the next command

Two bugs seen on this machine (Docker guard mode, the default when `docker` is installed): the agent said git
was not installed (the guard image had no git), and after Ctrl+C every later bash call failed with
"Broken pipe" (Ctrl+C killed the guard container). Automatic part:
```bash
cd "$REPO" && PYTHONPATH="vendor:." python3 -m pytest tests/test_guard_recovery.py -q </dev/null 2>&1 | tail -5
docker build -t ai-rex-guard:latest . 2>&1 | tail -3
docker run --rm --entrypoint git ai-rex-guard:latest --version
```
Expect: all passed; the build ends without error (it rebuilds only the local image, nothing is removed);
`git version 2.x`. If `docker` is missing, write "no docker: guard not used" and skip the rest of 7b.

HUMAN part (ask the owner, one short message, in GNOME Terminal, in `"$REPO"`): start `python3 -P -m runtime`, then
(a) prompt `run git status with the bash tool, then with the git tool`: both show the repo status, no
"git: not found" / "No such file or directory: 'git'";
(b) prompt `run the shell command: sleep 60`, press Ctrl+C while it runs: back to the prompt within a few
seconds, no traceback;
(c) prompt `run the shell command: echo after-interrupt`: the output shows `after-interrupt`, no "Broken pipe";
(d) repeat (c) once more: still works.
Record OK / what broke per item, verbatim.

## 8. Report

Write `docs/mint-test-report.md` in the repo with: date (`date -I`), commit (`git log --oneline -1`), one line per
step 2-7 with PASS/FAIL and short output excerpts, the exact list of deleted paths, the docker image listing,
the owner's answers from step 7, and any problems. Then commit only that file:
```bash
cd "$REPO"
git add docs/mint-test-report.md
git -c user.name="Peter Kokosharov" -c user.email="peter.kokosharov@gmail.com" \
  commit -m "docs: Mint test report" -m "AI-Models: <your own model id>"
git log --oneline -1
```
Use the owner's git identity as shown (it is his personal identity on this machine). Never run `git push`.
Tell the owner: "Report committed (<hash>), ready for you to push." The owner pushes himself.
