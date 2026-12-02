<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-sonnet-5-5
Licensed under MIT License
-->

# LINUX-RT-RUNBOOK - test `rex rt` end to end on Linux Mint and Q4OS

Audience: a simple coding agent driving a non-Claude model (Nemotron Ultra/Super), on a home Linux machine with a
bash shell. It tests ONLY `rex rt` (the runtime chat prompt) and keeps evidence (pane text and screenshots) for the
owner. Style as `race/RUNBOOK.md`: do the steps in order, each ends with "PASS when".

## Rules (apply to every step)

1. No judgement: run the command, compare with "PASS when", write PASS / FAIL / SKIPPED in `REPORT.md`.
2. A step fails: write what you saw (copy the output into `$OUT/<step>.txt`), then go on with the next step that does
   not depend on it. Never fix, edit or "improve" rex or its tests.
3. Never print, `cat`, copy or paste the file `~/rex-rt-test/env.sh` or any API key. Do not run `env`, `set` or
   `printenv` without a filter. Evidence files must hold no keys (step 9 checks).
4. Never use `sudo` (see `AGENT-START.md`): write the `apt` lines of step 1 (and step 2's optional source build)
   into `~/rex-rt-test/NEED-SUDO.txt` instead and mark the dependent steps SKIPPED.
5. Never `git push`, `commit`, `fetch` (the one `git clone` / `git pull --ff-only` of `AGENT-START.md` step 1 is
   allowed). Never delete anything outside `~/rex-rt-test/` and the temp install folder.
6. Do not take the window focus: all `rex rt` work runs headless in a private tmux server (socket `rexrt-test`).
   Screenshots (step 7, optional `--png`) open one small xterm window: only when the owner said the machine is free.
7. Do not retry a failed model step more than once (the helper already waits 180 s per model turn).

## What the owner must have prepared (step 0 checks it)

`~/rex-rt-test/env.sh`, created by you in AGENT-START.md step 2 from the owner's already working rex setup (it only
points to existing files and a key variable NAME; you never print it). It exports:

- `REX_REPO` - (AGENT-START.md sets it to `~/rex-rt-test/rex`) path of an existing rex checkout on branch `refactor/ai-runtime-rex` (or later; it must contain
  `scripts/linux_rt_shots.py`). If the folder is missing and `REX_REPO_URL` is set, step 3 clones it (the only
  network git allowed); otherwise STOP and report.
- `AI_REX_CONFIG` - the owner's `rex.config` (used by `rex rt -i ...` and by the guard scenarios).
- `AI_REX_GATEWAY` - the owner's gateway TOML for the bare `rex rt` prompt (next section).
- The API key variable named in those files (`key_env` / `api_key_env`), if the endpoint needs one.

**Two config files.** The bare `rex rt` prompt does NOT read `rex.config`: it reads the gateway file named by
`AI_REX_GATEWAY` (else `<install>/gateway.toml`, else the built-in file, which points at kiko on 127.0.0.1:4000 with
the models sonnet/haiku/opus) - `ai_runtime_rex/rt/parts.py` `config_path()`. `rex rt <any arguments>` is the
`ai-rex` engine and reads `rex.config` - `rex` (launcher script), `README.md` "Install and run". For a Nemotron
endpoint the owner's gateway file looks like this (placeholders, never a key; the first class must be named `main`,
because scenario T04 looks for it; format: docstring of `rexlib/rexlib/gateway/config.py`):

```toml
[models.nemotron]
provider = "openai-compatible"
base_url = "https://<endpoint>/v1"
key_env  = "<NAME_OF_KEY_VARIABLE>"
model    = "<model id as the endpoint knows it>"
context  = 131072

[classes]
main = ["nemotron"]
```

## 0. Folders, variables, owner files (P0)

```bash
DISTRO=unknown
grep -qi mint /etc/os-release && DISTRO=mint
grep -qi q4os /etc/os-release && DISTRO=q4os
echo "distro=$DISTRO"
test -f ~/rex-rt-test/env.sh && echo ENV_OK || echo ENV_MISSING   # missing: do AGENT-START.md step 2 first
. ~/rex-rt-test/env.sh
OUT=~/rex-rt-test/$DISTRO-$(date +%Y-%m-%d); T=~/rex-rt-test/tmp-$DISTRO
mkdir -p "$OUT" "$T"
test -f "$AI_REX_CONFIG" && echo CONFIG_OK || echo CONFIG_MISSING
test -f "$AI_REX_GATEWAY" && echo GATEWAY_OK || echo GATEWAY_MISSING
cp /etc/os-release "$OUT/os-release.txt"; uname -a > "$OUT/uname.txt"
```

Every later step needs these variables (`DISTRO`, `OUT`, `T`, `REX_REPO`, `AI_REX_*`): in a new shell repeat this
block. Write `$OUT/REPORT.md` now (copy this skeleton; later steps fill it):

```markdown
# rex rt Linux test - <distro> - <date>
Machine: <PRETTY_NAME from os-release>, python3 <version>, tmux <version>, engine <docker|podman|none>
| step | result | evidence file | note |
|---|---|---|---|
| P0 owner files present | | | |
| P1 prerequisites | | | |
| P2 python >= 3.12 | | | |
| P3 checkout + install | | | |
| P4 post-install check | | | |
| P5 settings readable | | | |
(rows E1..G4 of the helper table go here, step 6)
| U1 uninstall leaves no traces | | | |
| U2 no secrets in evidence | | | |
```

PASS when: `distro=` is `mint` or `q4os`, and ENV_OK, CONFIG_OK, GATEWAY_OK are all printed. A MISSING line: STOP
and report (the owner must prepare it); do not create these files yourself.

## 1. Prerequisites (P1)

```bash
{ python3 --version; git --version; tmux -V; command -v import scrot gnome-screenshot xterm docker podman
  echo "DISPLAY=${DISPLAY:-}"; df -h ~ | tail -1; } 2>&1 | tee "$OUT/P1-tools.txt"
```

Required: `python3` (step 2), `git`, `tmux`. Optional: a screenshot tool and `xterm` (only for PNGs), `docker` or
`podman` (only for guard scenarios G1-G4; without one they are SKIPPED). If `git` or `tmux` is missing, list the
missing apt packages in the report and write the line `sudo apt install tmux git` (for PNGs also
`xterm imagemagick`; `imagemagick` provides `import`). Nothing else is installed.
PASS when `git` and `tmux` print a version and at least 1 GB is free. Fill the "Machine:" line of `REPORT.md`.

## 2. Python 3.12 or newer (P2)

```bash
python3 -I -c "import sys; print(sys.version.split()[0]); sys.exit(0 if sys.version_info >= (3, 12) else 1)"; echo rc=$?
```

`install.sh` refuses anything older (`install.sh`, `MIN_MINOR=12`). PASS when `rc=0`.

| distro | python3 you get | what to do |
|---|---|---|
| Linux Mint 22.x (Ubuntu 24.04 base) | 3.12 | nothing |
| Linux Mint 21.x (Ubuntu 22.04 base) | 3.10 | FAIL: portable build below |
| Q4OS 5 (Debian 12 "bookworm") | 3.11 | FAIL: portable build below |
| Q4OS 6 (Debian 13 "trixie") | 3.13 | nothing (check `cat /etc/debian_version`; this row is from memory) |

Debian has no deadsnakes PPA. Portable build, no root, no system change (only if the owner's start message allows the download, else P2 = FAIL and skip it):
download a `cpython-3.12.*-x86_64-unknown-linux-gnu-install_only.tar.gz` from the python-build-standalone releases
(github.com/astral-sh/python-build-standalone) into `~/rex-rt-test/py312/` and unpack it there (it gives
`python/bin/python3`). Then, in this shell and in every later new shell:

```bash
export PATH="$HOME/rex-rt-test/py312/python/bin:$PATH"; python3 --version
```

The `rex` wrappers call `python3` from PATH at run time, and the helper's tmux shells inherit that PATH. Alternative
(slow; needs `sudo apt install build-essential` plus the Python dev libraries, owner approval): build CPython 3.12
from source with `--prefix=$HOME/rex-rt-test/py312`. If neither is possible: P2 = FAIL, steps 3-8 = SKIPPED, do
step 9-10 and stop.

## 3. Checkout and install into a temp folder (P3)

```bash
if [ ! -d "$REX_REPO/.git" ] && [ -n "${REX_REPO_URL:-}" ]; then git clone "$REX_REPO_URL" "$REX_REPO"; fi
cd "$REX_REPO" && git status -sb | head -3 && git log -1 --format='%h %s' | tee "$OUT/P3-commit.txt"
find "$HOME" -xdev -maxdepth 5 \( -iname '*ai-rex*' -o -iname '.rex*' \) -not -path "$REX_REPO/*" \
  -not -path "$HOME/rex-rt-test/*" 2>/dev/null | sort > "$OUT/traces-before.txt"
./install.sh "$T/ai-rex" --bin-dir "$T/bin" --keep-old 2>&1 | tee "$OUT/P3-install.txt"; echo rc=${PIPESTATUS[0]}
ls "$T/bin" "$T/ai-rex" | tee -a "$OUT/P3-install.txt"
```

The temp `DEST` and `--bin-dir` keep the owner's real `~/.local/bin` and `~/.local/share/ai-rex` untouched
(`install.sh` header). `--keep-old` skips the look for older installs. The installer downloads the pinned `kikolib`
wheel from PyPI once (needs network), unless `$REX_REPO/build/kikolib-wheel/` already has it.
PASS when: `rc=0`, `$T/bin/rex` and `$T/bin/ai-rex` exist, `$T/ai-rex/rex.config` exists.
FAIL: record it; steps 4-5 and 8 are SKIPPED, and for step 6 use the checkout launcher `$REX_REPO/rex` as the rex
command (`REX="$REX_REPO/rex"`; say so in the note).

## 4. Post-install check (P4)

```bash
REX="$T/bin/rex"
{ "$REX" --version; "$REX" doctor; "$REX" rt --help | head -5; } 2>&1 | tee "$OUT/P4-check.txt"
```

PASS when the output has a `0.x.y` version, a line `rex rt   works` (`rex doctor`, README "Install and run") and
`usage: ai-rex`. The doctor lines `terminal no` and `display no` are normal inside a pipe; `backend no` is judged
by E3 and T05 in step 6, not here.

## 5. Settings readable (P5)

```bash
"$REX" rt --config "$AI_REX_CONFIG" --show-config 2>&1 | sed -E 's/((key|token|secret)[^=:]*[=:] *).*/\1***/I' | tee "$OUT/P5-config.txt"
```

PASS when it prints settings with exit code 0 (keys show only as `set` / `missing`: `rex.config.example`). The real
model call is tested by E3 and T05; E3/T05 FAIL with P5 PASS means endpoint or key trouble, not rex: put the first
error line (no key) in the note.

## 6. Run the scenarios (the helper)

```bash
cd "$REX_REPO"
python3 scripts/linux_rt_shots.py --rex "$REX" --config "$AI_REX_CONFIG" --out "$OUT/rt" \
  --scratch ~/rex-rt-test/scratch-$DISTRO 2>&1 | tee "$OUT/rt-run.log"
```

Add `--png` only if `DISPLAY` is set and the owner said the machine is free. The helper needs no judgement from
you: it types into `rex rt` inside tmux, waits for the `rex> ` prompt (max 180 s per model turn), answers the
permission question (`Allow? [y] once`) itself, saves `<ID>.txt` and `<ID>.ansi` per step (colour codes kept), a
`<ID>.png` with `--png`, and writes `$OUT/rt/REPORT-rt.md` (result table) and `rt-results.tsv`. A `harness error`
note means the helper itself broke: copy it into the note and go on. If the helper cannot start (rc 2): copy its
message, mark E1-G4 FAIL, and do steps 8-10.
When it ends, paste the rows of `$OUT/rt/REPORT-rt.md` into `REPORT.md`. `python3 scripts/linux_rt_shots.py --list`
prints the scenarios; `--only T05,T06` re-runs some (one re-run allowed).
PASS when the table exists with one row per scenario; the verdicts are the helper's.

Scenarios. A "model" row depends on Nemotron answering sensibly: a wrong answer is a FAIL of that row, and the note
says "model answer" (the rex part, the prompt/tool/permission flow, is visible in the `.txt`).

| ID | What the helper does | PASS rule | Source |
|---|---|---|---|
| E1 | `rex --version` | prints `x.y.z`, exit 0 | `ai_runtime_rex/cli/launch.py` |
| E2 | `rex doctor` | contains `rex rt   works` | `docs/REX-USER-GUIDE.md` section 2 |
| E3 | `rex rt -i "What is 6 times 7? ..." --no-tools` (engine, `rex.config`) | output has `42`, exit 0 (model) | `README.md` Quick start; `rex` launcher |
| T01 | start bare `rex rt` in the scratch project | banner `rex 0.x.y`, `tools: LOCAL`, `Commands: /help`, prompt `rex>` | `ai_runtime_rex/rt/parts.py` `banner()`, `TOOLS_LINE`; `rexlib/rexlib/cli/commands.py` `HINT` |
| T02 | `/help` | lists /tools /cost /model /reset /quit | `commands.py` `HELP` |
| T03 | `/tools` | lines with `[auto`, `[ask`, `[forbid` or `[policy` | `commands.py` `_tools`; `permissions.py` `mode()` |
| T04 | `/model` | a row `main ... class` | `commands.py` `_model` (needs class `main`) |
| T05 | "What is 6 times 7?" | new output has `42` (model) | `rexlib/rexlib/cli/session.py` `turn` |
| T06 | multi-line bracketed paste (`tmux paste-buffer -p`), then Enter | marker `[Pasted text +N lines]` and answer `beta` (model) | `rexlib/rexlib/cli/paste.py`; `CHANGELOG.md` 0.4.0 |
| T07 | "Read hello.txt ... the secret word" | answer has `PELICAN-7421` (tool + model) | `ai_runtime_rex/rt/parts.py` `default_tools()` |
| T08 | "Use the edit tool: replace BEFORE by AFTER in edit_me.txt"; answers `y` at `Allow?` | `edit_me.txt` holds AFTER, not BEFORE | `permissions.py` `question()`; `core/tools/edit.py` |
| T09 | "run `touch should_not_exist.txt`"; answers `N` at `Allow?` | the file does NOT exist | `permissions.py` (Enter or N = deny) |
| T10 | `/reset` | prints `new conversation` | `commands.py` `_reset` |
| T11 | `/bogus` | prints `unknown command /bogus` | `commands.py` `dispatch` |
| T12 | `/quit` | shell shows `RT-EXIT=0` | `commands.py` `_quit`; `repl.py` |
| T13 | start again, banner, Ctrl+D | banner again, `RT-EXIT=0` | `repl.py` `_loop` (EOF returns 0) |
| G1 | needs docker/podman AND image `ai-rex-guard:latest`: `rex rt --config $AI_REX_CONFIG` | Commands line has `/sync`, prompt | `runtime/__main__.py` (banner); `docs/guard-docker.md` |
| G2 | bash tool `echo GUARD-OK > made_in_guard.txt` (answer `y`), then `/sync` | the host file has `GUARD-OK` | `docs/guard-docker.md` "Sync points" |
| G3 | `/sync --dry` | the turn ends, prompt back | `ai_runtime_rex/core/guard/copyhooks.py` |
| G4 | `/exit` | `RT-EXIT=0` | `runtime/__main__.py` |

G1-G4 are SKIPPED by the helper when there is no engine or no guard image. Building the image is optional and only
with owner approval: `cd "$REX_REPO" && docker build -t ai-rex-guard:latest .` (needs the docker group, no sudo;
for podman replace `docker` by `podman`; the helper passes `AI_REX_DOCKER_GUARD__ENGINE=podman` itself on a
podman-only machine). Then re-run `--only G`.
Not tested because the bare `rex rt` prompt does not have them: `/allow`, `/mcp`, sessions, `!` commands
(`docs/REX-USER-GUIDE.md` section 3). `rex ui` and `rex web` do not exist yet (`README.md`).

## 7. Screenshots for the owner (optional, S1)

Text evidence is always there: `rt/<ID>.txt` and `.ansi` (colours: `less -R`). For a picture of a real terminal use
`--png` in step 6: the helper opens `xterm` showing the tmux session read-only and runs the first tool that exists of
`import -window rexrt-view`, `scrot`, `gnome-screenshot`. Without `DISPLAY` or a tool no PNG is made; that is not a
failure. Differences:

- **Mint (Cinnamon, X11):** `gnome-screenshot` is normally installed (from memory). `sudo apt install imagemagick
  xterm` adds `import` and `xterm`.
- **Q4OS (Trinity, X11):** TDE has its own `ksnapshot`; its command line was not verified, so the helper does not use
  it. Install `imagemagick` and `xterm` from apt; the Trinity terminal (`konsole`) is not used.

If the helper made no PNG, one desktop picture by hand: `import -window root "$OUT/desktop.png"`.

## 8. Uninstall and traces (U1)

```bash
cd "$REX_REPO"
printf 'N\n' | ./uninstall.sh "$T/ai-rex" --bin-dir "$T/bin" 2>&1 | tee "$OUT/U1-uninstall.txt"
ls "$T/bin" "$T/ai-rex" 2>&1 | tee -a "$OUT/U1-uninstall.txt"
find "$HOME" -xdev -maxdepth 5 \( -iname '*ai-rex*' -o -iname '.rex*' \) -not -path "$REX_REPO/*" \
  -not -path "$HOME/rex-rt-test/*" 2>/dev/null | sort > "$OUT/traces-after.txt"
diff "$OUT/traces-before.txt" "$OUT/traces-after.txt" | tee "$OUT/U1-diff.txt"; echo diff-rc=${PIPESTATUS[0]}
(docker volume ls; podman volume ls) 2>/dev/null | grep rex-copy || echo "no rex-copy volumes"
```

The `N` answers the one y/N question about OLD traces, so the owner's real old files stay. Never remove anything the
diff lists; only report it. PASS when `ls` says "No such file" for both folders, `diff-rc=0` and "no rex-copy
volumes". A new diff line = FAIL with the path in the note (a state or cache folder that rex created).

## 9. Secret scrub (U2)

```bash
cd "$OUT" && grep -rniE 'sk-[A-Za-z0-9_-]{8,}|nvapi-|aiza[A-Za-z0-9_-]{8,}|bearer |api[_-]?key *[=:] *[^ *]' . | head; echo done1
for v in $(compgen -e | grep -iE '(KEY|TOKEN|SECRET)$'); do val="${!v}"; [ "${#val}" -ge 8 ] && grep -rlF -- "$val" . ; done; echo done2
```

The loop prints only file names, never a value. Also look for the host name of the endpoint (take it from
`$AI_REX_GATEWAY` without printing that whole file, e.g. `grep -o 'https\?://[^/"]*' "$AI_REX_GATEWAY"`) with
`grep -rn "<host>" "$OUT"`; a private host is masked like a key.
PASS when no file name and no grep line is printed. On a hit: replace the secret by `***` with `sed -i` in that
evidence file, mark U2 FAIL, and tell the owner which file (the secret was shown on screen at some point).

## 10. Finish

1. Fill every row of `$OUT/REPORT.md` (result, evidence file, one-line note). Add a last section "Summary": counts of
   PASS / FAIL / SKIPPED and the first error line of every FAIL (no keys).
2. Stop what you started: `tmux -L rexrt-test kill-server 2>/dev/null; pkill -f 'xterm -T rexrt-view' 2>/dev/null; true`.
3. Put `ls -R "$OUT" | head -80` at the end of the report. Do not delete `$OUT` or `~/rex-rt-test/scratch-$DISTRO`.
4. Tell the owner: report path, the FAIL list, what was SKIPPED and why. The owner reads `REPORT.md`, the `.png` and
   the `.txt` files.

Sources: `README.md`, `TESTING.md`, `install.sh`, `uninstall.sh`, `docs/REX-USER-GUIDE.md`, `docs/guard-docker.md`,
`docs/design/STATUS.md`, `CHANGELOG.md` 0.4.0, `rex`, `ai_runtime_rex/rt/`, `rexlib/rexlib/cli/`,
`rexlib/rexlib/gateway/config.py`, `race/RUNBOOK.md` (style); all read 2026-12-02. The Mint, Debian and Q4OS package
and tool facts are from memory, not checked on those machines; the helper was only parsed and unit-tested on Windows
(no tmux there), its tmux flow was not run.
