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
6. Never print, copy or save an API key (env.sh holds only paths and a variable NAME). Never `cat` `~/rex-rt-test/env.sh`. No bare `env` / `printenv`.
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

## Step 2 - env.sh (you create it from the rex that already works on this machine)

The owner uses rex daily here (Nemotron). He does NOT write env.sh: you do, and it only POINTS to the existing files
and to the NAME of the key variable. Never copy a key value anywhere. Do not `cat` files that may hold a key; to look
inside a candidate file print only matching lines: `grep -nE '^\s*(key_env|api_key_env|base_url|model|\[)' FILE`.

2a. If `~/rex-rt-test/env.sh` already exists, go to 2d.

2b. Find the existing setup (read-only):

```bash
echo "AI_REX_CONFIG=${AI_REX_CONFIG:-unset}"; echo "AI_REX_GATEWAY=${AI_REX_GATEWAY:-unset}"
command -v rex || echo "rex-not-on-PATH"
readlink -f "$(command -v rex)" 2>/dev/null
grep -nE 'AI_REX_(CONFIG|GATEWAY)|rex' ~/.bashrc ~/.profile ~/.bash_profile 2>/dev/null | sed -E 's/((key|token|secret|password)[A-Za-z_]*=).*/\1***/I'
ls -d ~/.config/ai-rex ~/.local/share/ai-rex ~/ai-rex ~/rex 2>/dev/null
find ~ -maxdepth 4 \( -name rex.config -o -name gateway.toml -o -name .ai-rex-install \) -not -path '*/rex-rt-test/*' 2>/dev/null
```

How rex itself finds its files (code: `ai_runtime_rex/runtime/rexconfig.py`, `ai_runtime_rex/rt/parts.py`):
- config: `AI_REX_CONFIG` if set, else `<install>/rex.config`; `<install>` is the folder holding the file
  `.ai-rex-install` (normally the folder of the `rex` launcher printed by `readlink -f` above).
- gateway: `AI_REX_GATEWAY` if set, else `<install>/gateway.toml`.

Choose `CFG` (the rex.config) and `GW` (the gateway TOML): an exported env value first, then the install folder, then
a `find` result. If there are several candidates, take the one in the install folder.

2c. Find the key variable NAME: `grep -nE '^\s*(key_env|api_key_env)' "$GW" "$CFG"` (value like `NVIDIA_API_KEY`;
call it `NAME`). Never print the value; at most check that it is set with `test -n "${!NAME}" && echo KEY_SET || echo KEY_UNSET`.
If it is UNSET in your shell that is fine when the owner's `~/.bashrc` exports it (then say so in the report).
If you cannot find `CFG`, `GW` or `NAME`: STOP, write what you found and what is missing into
`~/rex-rt-test/QUESTIONS.md`. Do not guess.

Write env.sh (paths absolute, no key value):

```bash
cat > ~/rex-rt-test/env.sh <<EOF
export AI_REX_CONFIG="$CFG"
export AI_REX_GATEWAY="$GW"
# key variable NAME used by the gateway: $NAME (its value comes from the owner's shell profile, never stored here)
EOF
chmod 600 ~/rex-rt-test/env.sh
```

2d. Load it, set the repo path, run the check:

```bash
. ~/rex-rt-test/env.sh
export REX_REPO=~/rex-rt-test/rex
test -f "$AI_REX_CONFIG" && echo CONFIG_OK || echo CONFIG_MISSING
test -f "$AI_REX_GATEWAY" && echo GATEWAY_OK || echo GATEWAY_MISSING
"$REX_REPO/rex" doctor 2>&1 | sed -E 's/((key|token|secret)[^=:]*[=:] *).*/\1***/I' | tee ~/rex-rt-test/doctor.txt
```

PASS when both files are OK and `rex doctor` ends without a traceback. If a file is MISSING, or doctor complains about
config, gateway or key: write it into `QUESTIONS.md` and stop. (Your `export REX_REPO` value wins over anything else.)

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
