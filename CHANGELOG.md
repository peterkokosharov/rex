<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-sonnet-5-5, claude-opus-5-6, claude-sonnet-5-6
Licensed under MIT License
-->

# Changelog

## 0.5.5 (2026-12-28)

Fixes from an independent review of 0.5.1 to 0.5.4.

**A broken push of host changes could undo your work.** When taking host changes into the copy failed half way (`tar`
error, time limit, Ctrl+C), the files that had landed later looked like the agent's work: a file you then deleted came
back, a change you reverted was written again. Now such files are marked before the first write; the host is not written
from them without a conflict, and they are pushed again at the next sync.

**Sub-agents keep the guard settings and the permission mode.** `Orchestrator` sub-agents got no `docker_guard`
(`read_only`, engine, network) and no `permissions.mode` / `defaults`. They do now. The one guard of the process is
made by the first configuration that needs it: a later one that asks for more restriction is refused with an error.

**Host replaces a file by a folder, or a folder by a file.** Every later sync failed. Removals now come before the
extract; a folder goes only when the sync has dealt with everything the agent had in it.

**The `pre_tool` hook judged old host files.** For MCP and `git` calls the copy was synced after the hook had answered.
It is now synced before the hook.

**Documented:** an MCP server runs on the host. A test runner there executes agent-written code outside the container,
`read_only` does not cover it, and a failed sync still lets the call run (guard-docker.md, AI-REX.md).

**`read_only` that protects nothing is refused.** `core/hooks/**`, `*.mk` or a missing path was accepted and ignored.
The guard copy now does not start: entries are plain paths that exist.

**No silent fallback past `read_only`.** Without a container engine the plain REPL and one-shot modes switched to local
tools, where the list does nothing. That is now a usage error; `--local-tools` and `/local on` warn.

**A broken `pre_tool` configuration no longer allows everything.** A malformed entry (a string, a mapping, a `cmd` typo)
was dropped and the call allowed; a misspelt `decision` key counted as no opinion. Both deny now.

**A refused `read_only` change stays visible.** It was listed once and then the copy kept the agent's version in silence.
Every later sync now counts it until the copy holds the host's content again.

**Smaller.** `read_only` accepts `core\hooks` and `./core`, and a wrong entry is named in the error. An error after files
had landed (an `OSError` in the pull, a failed acknowledgement) no longer loses the sync report.

**Faster syncs on large trees.** Looking for host changes checked every file each time (2 to 3 s for 5000 files on
Windows); unchanged files are now only `stat`-ed (about 0.5 s). `render_diagram` no longer writes into a `read_only` path.

**A link the agent left in the copy could carry the push elsewhere.** With `current -> v2` in the copy, a new host file
`current/x` could empty `v2/x`, and the next sync deleted your files there; a host edit below a linked folder was written
into the link's target. Links above the pushed paths are now removed first. A linked folder on the host no longer brings
files from where it points into the copy.

**Edits without a place are saved.** When the host turned a folder into a file (or back) while the agent had edited
there, the edit was refused and later removed. It is now saved under `conflicts/`, and the changes are listed once more
right before anything is removed from the copy.

**A change to a file held by a scanner or editor was lost.** It was reported as refused and never offered again. It now
stays "to retry", and on Windows rex waits a moment first.

**No second sync between the hook and the call.** A background process in the container could swap a file after the hook
had judged it.

**A host change with the same size and time is no longer overwritten.** The content is compared before a host file is
written or deleted. (Taking host changes into the copy still looks at size and time.)

**Broken hook configuration: better message.** It names the key or value, the allowed keys and the file to repair; a
malformed `post_tool` is reported instead of dropped.

**`from ai_runtime_rex.core.guard import sandbox` failed** (since the sandbox moved to `extras`). It works again.

**An agent without a `network` setting never inherits one.** If the running guard has a network and a later
configuration has no `docker_guard.network` key, it is refused like any request for more restriction.

**The end of a session no longer loses what could not be written.** A file held by another program or marked read-only
was "to retry" and then removed with the volume. It is saved under `conflicts/` now. Waiting for held files is limited to
about 1 s per sync, saved copies no longer block or overwrite each other, and the link check looks at each folder once.

**The end of a session no longer drops unsaved work with the volume.** An unapproved bulk or big change was dropped with the volume, and
so was everything after a failed or interrupted last sync. It is now saved under `held/`, and while anything is unsaved the
volume is kept, named, and exempt from the start-up sweep. Limits (guard-docker.md): files refused for their name or
kind, writes after the last change list, a session killed before its end, a rex with another state folder. A file the
guard cannot read (`chmod 000`) is left out of the change list and nobody is told (to fix in 0.5.6).

**Live check** (guard-docker copy mode, Linux under WSL2 with Docker, 2026-12-28): the automated steps of
docs/RUNBOOK-guard-copy-live.md passed. Not run: Ctrl+C and a stopped engine (need a person), podman, Windows, macOS.

**A file above `sync_max_file_bytes` never left the copy** (also in 0.5.4): after your yes it was reported as "changed
while syncing" at every sync. It lands now, and at the end of a session an unapproved one is saved under `held/`.

## 0.5.4 (2026-12-24)

**Read-only paths for the guard copy.** `docker_guard.read_only` is a list of files and folders of the workspace whose changes
never reach the host. A `pre_tool` hook sees the command, not what a script does; this holds at the sync, for every writer.
- `docker_guard.read_only_except` names exact files inside such a folder that may change; new files there stay refused.
- Refused changes are listed in the sync report; there is no question and no approval for them.
- Limit: it covers the sync. The typed `git` tool (`checkout`) and MCP servers work on the host.

## 0.5.3 (2026-12-24)

**An MCP server sees the files the agent just wrote.** The server runs on the host, the agent writes in the guard copy, and
the copy was synced only after an MCP call. A tool that reads the project (a test runner, a linter) worked on old files.
- The copy is now synced before every MCP call too, also one marked read-only (`docker_guard.sync = turn`, the default).
- Known limit: a failed sync is a note on stderr and the call still runs. Held files (`Makefile`, `package.json`, ...) stay
  in the copy as before, so the server sees their old version.

## 0.5.2 (2026-12-24)

**The guard copy follows the host.** Until now rex copied the workspace into the container once per session, so the agent
kept reading old files after you, or a program started through an MCP server, changed them.
- At the start and end of a turn, before a rex `git` call, after an MCP call (not one marked read-only) and on `/sync`,
  files changed, added or deleted only on the host are taken into the copy and listed in the sync report. With
  `docker_guard.sync = manual` only `/sync` and `git` do it.
- A file the container changed is never overwritten by this. When both sides changed one file, the host file stays and
  the container version is saved aside, as before; the next sync then takes the host file into the copy.
- The copy-in rules still decide what may enter. A new file that git does not ignore (also a new `.env`) now reaches the
  copy during the session, not only at the next start.
- Known limit: a command still running in the container that writes a file in the moment it is refreshed can lose that write.

## 0.5.1 (2026-12-24)

**Security: sub-agents of the Python API now stay under your hooks.**
- `Orchestrator` sub-agents ran without the `hooks` and `permissions.deny` / `ask` rules of the config given to it, so a
  `pre_tool` guard was never called for them. Both are passed on now. Allow rules are not: a sub-agent has nobody to ask.
- `REX.run_agent` crashed with a `TypeError` at its end (also on an error), and `REX.spawn_subagent` at the start: the
  events carried fields that `HookContext` does not have. The values are now in `context.metadata` (`output`, `error`,
  `child_id`).
- Known limits, unchanged: the role policies' own `permissions` and `sandbox` are not enforced, and an `Orchestrator`
  sub-agent works in the current folder of the process, not in the git worktree made for it.

## 0.5.0 (2026-12-22)

**Security (steps 7a-7s).**
- Bash commands are judged by two lists kept as plain text files (`rex_tools/permissions/data`): allowed and denied
  commands, in four levels (allowed, ask, sticky ask, hard deny). Unknown commands ask, also under skip mode.
  Power, logout, lock and session commands are always denied.
- Your own override files (user and project) can change the lists; an "always" answer is stored and kept; `sudo` is an opt-in.
- Secret files (keys, tokens, `.env` ...) ask in normal mode and are denied under skip.
- 7s: an unquoted `**`, a glob with a `(...)` qualifier, `=cmd` and a `^` glob ask on every shell; zsh, ksh, fish, csh or an
  unknown shell (the kind comes from the real shell path) asks on every unquoted glob; a drive-relative `C:x` path asks.
- rex refuses to run as root or Administrator; there is no flag or override.
- Bash output is capped; terminal escape sequences are removed from output, and a command that sends them asks.
- git tool fixes: file paths stay inside the workspace (also backslash paths on POSIX), git options that run programs are
  denied, git control files stay protected.
- The command normaliser handles caps, glued redirects, cmd slashes, ssh and brace forms; every gate fails closed.
- Opus audit fixes (7o): option allow-lists in the allowed file (`only`, `subonly`) for `rg` and `git grep`, abbreviated long
  options no longer slip past a deny pattern, `sort uniq xxd tree jq date file` ask (they can write or run), `<` input
  redirections and secret globs / `..` / backup copies are checked, recursion by `grep -d recurse`, `rg`, `diff -r` asks,
  and the answer "always" is refused for programs that can start, write or reach the network (`[never-always]` section).
- Opus re-review fixes (7p): an unquoted glob or brace group in an argument of an allowed command asks (rex does not
  expand it against the disk; quoted patterns such as `grep 'a*b'` or `find -name '*.py'` pass); every recursive read over
  a folder asks (`grep -r`, `rg`, `diff`, `git diff --no-index`), not only over the workspace root; `cd` is allowed only
  with one literal path inside the workspace, and any other `cd` makes the whole command ask; the answer "always" saves
  only read-only heads (`[always-ok]` section, an allow-list replacing the `[never-always]` block-list; anything else is a
  one-time "yes"); more secret names (`.env*`, `#.env#`, `id_rsa*` and the other key names with any suffix); `fc` is
  cmd-only, `git log --show-signature` and `%G` formats ask, `echo x &>/dev/null` is allowed in both modes.
- Opus re-review of 7p, fixes (7q): globs and recursive targets are checked against the real files instead of guessed from
  the command text: an unquoted glob is expanded from the working folder (dotfiles included), a recursive read
  (`grep -r`, `grep -d <anything but read/skip>` also abbreviated, `rg`, `diff`) walks the folder, and the command runs
  when every file reached is inside the workspace (links resolved), no secret, no 8.3 short name and under 20000 entries /
  2 s; otherwise or on any error it asks. So `rg TODO`, `grep -rn x src`, `cat *.py`, `wc -l src/*.py`, `head docs/*.md`,
  `git diff -- '*.py'` and `cd src && rg x a.py` run in a clean tree. `cd` is followed through the chain: later relative
  paths count from the new folder for every check, and `cd` into a secret folder (`.git`, `.ssh`, also through `..` or a
  link) asks. `printf -v` asks (it set `PATH`); any path part like `ENV~1` / `GIT~1` asks on every OS; a bare name that is
  a link leading outside or to a secret asks; "always" keeps the shipped option rules of a command (`rg --pre` still
  asks after `!rg`). The cmd-norm wrapper-chain timing bound is 1.0 s (it failed once under parallel load).
- Opus re-review of 7q, fixes (7r): a glob bracket with `^` or a class (`[^x]`, `[[:alpha:]]`, `[[=i=]]`) asks (bash and
  Python match it differently), also in redirections and git pathspecs; `rg` reads hidden files too (an ignore file can
  whitelist `.env` / `.git` with `!` lines), so plain `rg TODO` asks in a git repository while `rg TODO src` runs; any
  word starting with `~` other than `~` or `~/...` (`~+`, `~-`, `~user`) asks; `..` in a `cd` path asks; `<` and `<>`
  targets are joined with the folder `cd` led to before every check; a link inside a walked folder that leads to a
  secret asks; the glob expansion counts every match against the entry cap. Budget rex_tools 9131 -> 9148.
- Breaker: 870 attacks in 2 modes, 0 bypasses (a ratchet test keeps it so).

**rex layers 5: the MCP client is its own library `rex_mcp`** (folder `rex_mcp/`, version 0.1.0, PyPI name `rex-mcp`, not published yet): `McpClient.connect`, `load_servers`, `McpError`, README, examples, tests. `ai_runtime_rex.core.mcp` re-exports it; the ai-rex flags (`ai_runtime_rex.core.mcp.cliconfig`) and the tool adapter (`core/tools/mcp_tool.py`) stay in rex. No behaviour change.

Removed the deprecated alias packages runtimelib, orchestrator, rex_runtime_lib; import ai_runtime_rex.core / ai_runtime_rex.extras.orchestrator / ai_runtime_rex.runtime.embed instead.

**rex web review fixes (S5/S6).** The login cookie no longer returns the API token (the page keeps it in sessionStorage);
permission cards say "sending..." until the server confirms and come back on a failed send; a reload keeps the session
(no close on page hide, 120 s idle reaper); Enter in the `rex web` console prints a fresh start link; Enter sends and
Shift+Enter is a new line; one round Send/Stop button inside the prompt box (Esc also stops a busy run when no card is
open); tool rows appear in event order and show `fileops read notes.txt`; a missing docker/podman gives one clear line
and a start warning; a reloaded page gets the live state (running / busy) from the server and the turns as events; the page icon is now our own T-rex (`scripts/make_web_icon.py`, stdlib only).

**`rex rt` fixes and `rex cli` back.** `-o FILE` keeps the text of an answer cut off at the output limit and says
"output truncated" on stderr; the context windows of the nemotron and mistral-large-4 models are built in, `--context N`
overrides any window, and a one-shot run notes an unknown window before compacting; a bare `-` or an unknown option
fails with exit 2 and a did-you-mean hint. `rex cli` (the terminal UI) starts again (reopened 2026-12-13) and now has a chat (step C1: the engine runs as a
`--jsonl` child that dies with the window; transcript, prompt, status line, permission box, Esc / Ctrl+C stop);
it reports a missing terminal or py_vision_free clearly. The whole concept is visible: `rex doctor`, `rex help` and the
`/doctor` of the ai-rex prompt list rt, cli, wizard, ui, web and doctor; planned modes (`rex wizard`, `ui`, `llmproxy`, `mcp-server`) say
"not implemented yet" and exit 2; TUI menu items without a function stay selectable and say so in a message box.

**Security manager (SM design steps 1-4).** A tool call is an `Action` checked by `SecurityManager`; bash parts that
run git outside a local allow-list (push, fetch, pull, send-pack, subtree, remote update, aliases, `git config`) are
denied by default in every mode, and an opaque command word or script file is never auto-allowed. The opt-in is an
allow rule that names the operation (`bash(git push*)`); `bash(*)` does not opt in. `rex rt` (the prompt) now uses the
user's permission rules and hooks and checks webfetch redirects. **Behaviour changes:** `git(...)` rules no longer
match the commit message (a rule such as `git(commit fix*)` stops matching; use `git(commit*)`); an allow-always for a
commit now stores `git(commit)`; `git branch` (a listing) is allowed without asking. The push opt-in does not run in
local mode until SM step 13: the local bash tool still refuses `git push`. Git environment variables that start another
program (`GIT_EDITOR`, `GIT_PAGER`, `GIT_SSH_COMMAND`, `PAGER`, `EDITOR` ...) are denied for git commands; a shell
reading stdin (`curl x | sh`) is never auto-allowed; `.gitattributes` is protected like `.gitmodules` in guard mode.

**Bash always asks (SM step 14; the scanner is split, not yet cut, and `core/tools/bash.py` is still over 500 lines).** In every mode a bash call is asked (denied without an asker); allow rules
for `bash` are dropped at load with a warning, and an "always" answer for bash is no longer stored as a rule. Role
profiles (`lib_runtime_rex`: kurt, elsa) keep their allow-listed commands: their file is the one place that may allow
bash until typed capability actions (SM step 12) replace them. The git-environment check now looks at names being
SET (`NAME=`, `export NAME`, `read NAME`, `printf -v NAME`), not at text that mentions them.
A `pre_tool` hook may tighten bash (deny, ask) but never allow it without the question. The role-profile switch
`permissions.profile_bash_allow` is an object only a profile can set (`PROFILE_BASH_ALLOW`); config files, `.env` and
`AI_REX_*` variables cannot produce it. `rex rt` treats bash as an outward tool (always asks, no "always" answer).
The example profiles kurt and elsa now list exact commands only (no trailing `*`): no curl with other hosts or
upload flags, no `mvn deploy` / `exec:exec`, no `git log --output=` / `--ext-diff`, no `pytest -p` / `-c`.
The bash scanner is split into `bash_parse.py`, `bash_words.py` and `bash_allow.py`; `bash_parse.py` and `rules.py`
are under 500 lines (no behaviour change).

## 0.4.0 (2026-12-01)

**Guard: copy mode is the only mode.** The container works on a copy of the workspace in a private engine volume and
rex syncs validated changes back (end of each turn, `/sync`, before a rex `git` call, end of the session). The old
bind-mount mode is removed: `docker_guard.mode = mount` is now an error that names the change. Removed with it:
the read-only `.git` mounts, the git control-file watcher, the guard `git.*` calls and the nested-repo scan (about
1500 lines of code and tests). Added: the sync manifest lives in a second volume outside `/workspace`; held and
conflicting container versions are cleaned up at start (`copy_keep_sessions` 10, `copy_keep_days` 7); `/sync` is shown
in the REPL banner; sub-agent worktree bind mounts (`SandboxManager.get_container_mounts`) are refused in guard mode.
Rebuild the guard image after updating. See `docs/guard-docker.md`.

**Fixed: pasting several lines into `rex rt`** is one prompt, not one prompt per line (bracketed paste where the
terminal sends it, otherwise lines that arrive within a few milliseconds). The paste is shown collapsed in the input
line as `[Pasted text +N lines]` and sent whole, like Claude Code. The `rex rt` prompt is now `rex> `.

**Changed: `rex cli` (the terminal UI) is not shipped in this release** (a mockup: dialogs do not work, no chat).
`rex cli` prints "not available in this release, use `rex rt`"; it is gone from the help, `rex doctor` and the docs.
The code stays.

**Version** is 0.4.0 (`ai_runtime_rex.__version__`; `pyproject.toml`, the zip and the deb read it from there).
`rexlib-py` keeps its own version.
