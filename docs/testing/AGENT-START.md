<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-sonnet-5-5
Licensed under MIT License
-->

# AGENT-START - read this first, then run the Linux rt test

You are a coding agent on the owner's Linux machine (Mint or Q4OS). Your job: test `rex rt` and write a report.
Follow this file literally. Do not be creative. If a rule and a step disagree, the rule wins.

## SAFETY RULES (hard)

1. Work only inside `~/rex-rt-test/` (create it with `mkdir -p`). Do not write anywhere else.
2. NEVER use `sudo`. If a package is missing, append the exact line (e.g. `sudo apt install tmux`) to
   `~/rex-rt-test/NEED-SUDO.txt`, then go on with what does not need it, or stop if nothing is left.
3. Never delete or edit anything outside `~/rex-rt-test/`.
4. Never edit files of the rex checkout (`~/rex-rt-test/rex`): only read and run them.
5. Never `git push`, `git commit`, change git config or credentials.
6. Never print, copy or save an API key. Never `cat` `~/rex-rt-test/env.sh`. No bare `env` / `printenv`.
7. No network except: the `git clone`/`git pull` below, the installer's one PyPI download, and the model endpoint.
8. Leave no background process running at the end (tmux sessions, xterm, servers).
9. If unsure about anything: stop and write the question into `~/rex-rt-test/QUESTIONS.md`.

OpenCode only: first copy the permission file (one command, you do it yourself), then restart nothing else:
`cp ~/rex-rt-test/rex/docs/testing/opencode.json ~/rex-rt-test/opencode.json` (clone first, step 1) and work from
`~/rex-rt-test/` as the working folder. Do not use `--auto`.

## Step 1 - get rex

```bash
mkdir -p ~/rex-rt-test && cd ~/rex-rt-test
if [ ! -d rex/.git ]; then
  git clone --branch refactor/ai-runtime-rex https://github.com/peterkokosharov/rex.git ~/rex-rt-test/rex
else
  git -C ~/rex-rt-test/rex pull --ff-only
fi
git -C ~/rex-rt-test/rex log -1 --format='%h %s'
```

If the clone fails (no network or no access): write why into `QUESTIONS.md` and stop.

## Step 2 - the owner's files

`~/rex-rt-test/env.sh` must exist (written by the owner; you never read it). It must set `AI_REX_CONFIG` and
`AI_REX_GATEWAY`. Before you run the runbook, set `REX_REPO=~/rex-rt-test/rex` by running
`export REX_REPO=~/rex-rt-test/rex` after `. ~/rex-rt-test/env.sh` (your value wins). If `env.sh` is missing, write
that into `QUESTIONS.md` and stop.

## Step 3 - the test

Open `~/rex-rt-test/rex/docs/testing/LINUX-RT-RUNBOOK.md` and do it from step 0 to the end, exactly. Every step
ends with "PASS when". A failed step is recorded (PASS / FAIL / SKIPPED in `REPORT.md`), never fixed. Where the
runbook says "ask the owner" or "owner approval" (sudo, downloads, docker build, `--png`): do not ask; mark that
part SKIPPED, add the apt line to `NEED-SUDO.txt` if it is a package, and go on.

## Step 4 - finish

1. `tmux -L rexrt-test kill-server 2>/dev/null; pkill -f 'xterm -T rexrt-view' 2>/dev/null; true`
2. Check that nothing of yours still runs: `tmux -L rexrt-test ls` must say there is no server.
3. Write ONE line into `~/rex-rt-test/DONE.txt`: `<date> <distro> PASS=<n> FAIL=<n> SKIPPED=<n> report=<path of REPORT.md>`.
4. Tell the owner: where `REPORT.md` is, the FAIL list, and whether `NEED-SUDO.txt` / `QUESTIONS.md` exist.
