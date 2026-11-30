<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-sonnet-5-5, claude-opus-5-5
Licensed under MIT License
-->

# ai-rex: the engine command

`ai-rex` is the small, script-safe command of rex. With no arguments in a terminal it opens the interactive agent
in the current folder (the workspace). With `-i`, `-f` or piped input it answers once and exits. It is configured
by flags and **environment variables only**; it never writes a config file. (`rex`, the future TUI, is a separate app.)
It has no model of its own and bundles no gateway: it connects to an external OpenAI-compatible endpoint (kiko, LiteLLM, a provider). See [CONNECTING-MODELS.md](CONNECTING-MODELS.md) for exactly how.
What it does write, precisely, is listed under "Files it reads and writes" below.

**Changed 2026-11-28:** the plain REPL and one-shot runs no longer read `~/.config/ai-rex/config.yaml` or
`~/.config/ai-rex/.env` (and no longer migrate `~/.config/runtime`). Settings that lived there (endpoint, model,
permission rules, hooks, MCP servers, `workspace.trust`, ...) now come from flags and `AI_REX_*` variables, or you
start with `--config ~/.config/ai-rex/config.yaml` to get the old behaviour. `--jsonl`, `--acp`, `ai-rex skills` and
`ai-rex profile` still read the file.

### Files it reads and writes

In the plain REPL and one-shot runs (no `--config`, `--env-file`, `--jsonl`, `--acp`):

- **Written:** the REPL history (`~/.config/ai-rex/history`), the conversation log
  (`~/.config/ai-rex/history.jsonl`, or `AI_REX_SESSION__HISTORY_FILE`), `--session` / `--continue` files, and
  whatever the model writes in the workspace through its tools (after you allow it). Nothing else.
- **"Allow always" answers for files and folders** inside the workspace go to the persistent **allow buffer** (see
  "Allow buffer (long runs without Docker)"): `<install folder>/state/allow-buffer/` for a portable install,
  `AI_REX_STATE_DIR/allow-buffer/` when that variable is set, else `<workspace>/.ai-rex/allow-buffer/` (a repo
  checkout). Other "always" answers (commands, web domains, git) last for the running session only; set
  `AI_REX_PERMISSIONS_FILE=<path>` to keep them in that one file across runs (it is read at start and updated on
  every "always").
- **Read, never written:** the user-level `~/.config/ai-rex/AGENTS.md` and instruction layers in
  `~/.config/ai-rex/agents/` (see "How the agent is instructed"), the install folder, and the workspace.

`--config`, `--env-file`, `--jsonl` and `--acp` keep the older behaviour: they read the config file, store "allow
always" rules per workspace in `~/.config/ai-rex/permissions/`, and copy an old `~/.config/runtime` folder to
`~/.config/ai-rex` once (the old folder is kept). `ai-rex skills` and `ai-rex profile` read the config file but
write nothing.

## Install and run

From a checkout (no install): `C:\private\rex\ai-rex.cmd` (Windows) or `/path/to/rex/ai-rex` (Linux/macOS). This needs
`kikolib`: a pip-installed one (`python -m pip install "kikolib>=0.3.1,<0.4"`, user site or a venv) or the cached
pinned wheel in `build/kikolib-wheel/` (fetch it once: `python scripts/kikolib_wheel.py path`). The installs below carry
kikolib themselves (the pinned PyPI wheel, downloaded once into `build/kikolib-wheel/`; offline afterwards).

Portable install into ONE folder (no shortcut; the user PATH entry only with `--path` or a yes to the question):

```
python scripts\install_ai_rex.py C:\Users\<you>\apps\ai-rex --path
```

It writes `ai-rex.cmd` and `rex.cmd` (`rex rt ARGS` = ai-rex; a bare `rex rt` is the smaller rexlib prompt, which always runs its tools LOCALLY, never in the guard; `rex cli`, `rex doctor`, `rex help`) and prints the full
launcher path, e.g. `C:\Users\<you>\apps\ai-rex\ai-rex.cmd`. `--path` adds the folder to the user PATH (HKCU
`Environment`, only if missing), `--no-path` never; restart IntelliJ or VS Code once so their terminals see it.
Uninstall: run `uninstall.cmd` in the folder (it also removes the PATH entry it added) (`python scripts\install_ai_rex.py --uninstall <folder>` also works). `uninstall.cmd` in the
repository root also lists traces of older installs (for example `%USERPROFILE%\.config\ai-rex`) and removes them
after one y/N question. With pip: `pip install .` gives an `ai-rex` console script.

Linux, macOS, FreeBSD: `./install.sh` (POSIX sh, no pip or venv) installs into `~/.local/share/ai-rex` and writes
the wrappers `~/.local/bin/ai-rex` and `~/.local/bin/rex`; `./uninstall.sh` removes them and the folder. Details: README, "Install".

### Files ai-rex touches

A portable install keeps everything it writes in its folder; uninstall = delete the folder (plus the wrappers on
Linux/macOS and the optional user PATH entry on Windows: `uninstall.cmd` / `uninstall.sh` remove them).

| What | Portable install | From a checkout or the .deb |
|---|---|---|
| Code, launcher, `rex.config`, `rex.config.example` | `<install>/` (Windows zip: `rex\`) | the checkout |
| REPL input history | `<install>/state/history` | `~/.config/ai-rex/history` |
| Run history (prompts and answers) | `<install>/state/history.jsonl` | `~/.config/ai-rex/history.jsonl` |
| Sessions (`--session`, `--continue`) | `<install>/state/sessions/` | `~/.config/ai-rex/sessions/` |
| Allow buffer ("allow always" answers) | `<install>/state/allow-buffer/` | `<workspace>/.ai-rex/allow-buffer/` |
| Saved permission rules | `<install>/state/permissions/` | `~/.config/ai-rex/permissions/` |
| Wrappers (Linux/macOS) | `~/.local/bin/ai-rex`, `~/.local/bin/rex` (removed by `uninstall.sh`) | - |
| User PATH entry (Windows, `--path`) | HKCU `Environment` `Path` (removed by `uninstall.cmd`) | - |

Upgrade: installing again into the same folder keeps `state/` (remembered permissions, history, sessions) and `rex.config` (older installs: `ai-rex.json`); installing into a NEW folder starts without them (copy `state/` and those files over by hand if you want them).

The Windows zip (`install.cmd`, or run unzipped from `payload\rex\`) is a portable install too since cleanup
step 5: it ships `rex\.ai-rex-install`, so `<install>` is the `rex\` folder (`%USERPROFILE%\apps\ai-rex\rex\`):
`rex\rex.config` is read and state goes to `rex\state\`. Before, the zip used `~/.config/ai-rex` and the workspace
like a checkout; history, sessions and saved permission rules from that time stay there and are not moved.

`AI_REX_STATE_DIR` moves the state folder anywhere. Read, never written by a portable install: the user files
`~/.config/ai-rex/AGENTS.md`, `~/.config/ai-rex/skills/`, `~/.config/ai-rex/agents/`; the older YAML config
`~/.config/ai-rex/config.yaml` and `.env` (only `--jsonl` / `--acp` without `--config`, or `--config X.yaml`);
`~/.kiko/kiko.db` (only `/doctor`). In the workspace: `AGENTS.md` (read) and the files you allow the model to write.
The diagram tool's temporary folder is deleted after each call.

### IntelliJ terminal

Open the terminal tab (cmd, PowerShell or Git Bash), `cd` into the project and run the launcher by its full path
(or add the folder to PATH yourself if you want the bare name). The project folder is the workspace.

```
C:\Users\me\apps\ai-rex\ai-rex.cmd                              # interactive
C:\Users\me\apps\ai-rex\ai-rex.cmd -i "what does this project do?"
git diff | C:\Users\me\apps\ai-rex\ai-rex.cmd -i "review this diff" --no-tools
```

Permission questions (writes, commands) are asked in the terminal (on stderr, so `>` redirection never catches
them). Piped runs, `--json` and `--non-interactive` never ask: what would ask is denied (exit 3).

### Where tools run

The REPL and one-shot runs give the model the full coding tool set (fileops, bash, edit, git, webfetch, websearch,
render_diagram, skills); `--no-tools` turns them off. With a `docker` command on PATH they run in the Docker guard
(see `docs/guard-docker.md`). **Without Docker** (the usual Windows desktop) they run on the host in the workspace
behind the permission gate: reads are allowed, every write or command asks first. The REPL banner says
`tools: local (Docker not found) ...` when this happens. `--local-tools` forces local mode;
`AI_REX_CLI__UNSAFE_LOCAL_TOOLS=false` forces the guard (tool calls then fail without Docker). The guard engine is `docker_guard.engine` (`docker`, `podman` or a full path); the fallback to local tools applies only when
that setting is NOT set. If you set it and the engine is missing, ai-rex stops with an error and never runs the tools locally. Do not point it at
an untrusted repository in local mode.

**Which shell runs commands.** The tool is called `bash`, but `--shell` / `AI_REX_SHELL` / config `tools.shell`
pick the shell (flag beats environment, environment beats the config file): `auto` (default), `bash`,
`powershell` or `cmd`. What `auto` means:

- **Windows:** the shell recorded at install time (see below); without a record (a repo checkout) `SHELL` when it
  points to an existing `bash.exe` (Git Bash sets it), else Git Bash, else PowerShell (`pwsh`, then Windows
  PowerShell 5.1), else `cmd.exe`.
- **Linux, macOS, FreeBSD and the other BSDs:** your login shell from `SHELL` first (when it is an absolute path to
  an executable). Only when `SHELL` is missing or invalid: FreeBSD / BSDs `/bin/sh`; Linux `bash`, else `sh`;
  macOS `zsh`, else `bash`, else `sh`.
- The syntax family comes from the shell's name: `sh`/`dash`/`ash` POSIX sh, `bash`, `zsh`, `ksh`/`mksh` Korn
  shell, `fish` (warned: not POSIX), `tcsh`/`csh` (warned: C shell). The tool description, the system prompt, the
  REPL banner, `/context` and every tool result name the shell, its path and the syntax, so the model writes the
  right commands.

**Shell recorded at install (Windows).** `scripts\install_ai_rex.py` looks for Git Bash (PATH, then
`%LOCALAPPDATA%\Programs\Git\bin\bash.exe`, then `%ProgramFiles%\Git\bin\bash.exe`). Found: it records it with its
full path without asking. Not found: it asks once, `1) PowerShell` (pwsh if present, else Windows PowerShell 5.1)
or `2) cmd`. `--shell git-bash|powershell|cmd` answers for a non-interactive install; with nobody to answer it takes
PowerShell. The choice is written to `<install>\rex.config`, section `[tools]` (`shell`, `shell_path`; older installs: `ai-rex.json`, read only as a fallback); `install.cmd`
in the install folder redoes just this step (also with `--shell`). At run time the order is `--shell` >
`AI_REX_SHELL` > config `tools.shell` > the recorded shell > automatic detection. If the recorded shell is gone,
ai-rex prints one line (`recorded shell C:\...\bash.exe not found; run install again or use --shell`) and uses
PowerShell for that run, never cmd silently. PowerShell gets the command as `-EncodedCommand` with `-NoProfile -NonInteractive`,
UTF-8 output and the native program's exit code; `cmd` runs `cmd.exe /d /s /c`. In Git Bash, `cmd /c ...` and
`cmd.exe /c ...` work (Git Bash would otherwise turn a lone `/c` into `C:/`). `!` commands in the REPL and
`ai-rex "!..."` use the same shell and runner (not scrubbed: it is your own command). Rules for every command:
stdin is empty; the call ends when the shell ends, so a launched program (`start "" app`, `start msedge x.html`,
`xdg-open`, `server &`) keeps running and does not block the agent (its late output is collected for 1 s); a
timeout kills the command's whole process tree (on Windows a job object, so background children are included);
Ctrl+C in the REPL ends a running command at once (exit 130, `[interrupted]`). An unknown `AI_REX_SHELL` /
`tools.shell` value means `auto`; a named shell that is not installed fails the call with a clear message.

## Allow buffer (long runs without Docker)

Without Docker every write (and, with `AI_REX_PERMISSIONS__DEFAULTS__READ=ask`, every read) asks first. The allow
buffer remembers your "always" answers for paths, so after a while almost everything the agent needs is approved
and it runs on its own for days or weeks, without a container.

- **What is stored:** paths (files or folders) per kind of access: `read`, `write`, and `exec` (the working folder
  of a shell command). A folder entry covers everything below it. The permission prompt says what "always" will
  remember (`('always' is remembered in the allow buffer: write src/app.py)`) and offers `[f] always for src/` to
  approve the whole folder at once.
- **Commands are not paths:** an `exec` entry only records where commands were approved; it never runs a command
  without asking. Commands keep the normal rules and their own "always" command rules (session only, or
  `AI_REX_PERMISSIONS_FILE`).
- **Only inside the workspace:** paths are made absolute, symlinks (and junctions) resolved, compared case-
  insensitively on Windows. Anything outside the workspace (`..`, a symlink leading out, another drive, a UNC path)
  is never stored and never allowed by the buffer: it asks every time. Entries in the file that point outside the
  workspace are ignored.
- **Precedence:** deny rules always win, then ask rules, then allow rules, then the buffer, then the mode default.
  The buffer only turns an "ask" into "allow"; it never overrides a deny. Writes into the buffer folder itself (when
  it is inside the workspace) are always denied.
- **Limits of the rules.** `fileops` and `edit` deny/ask rules match the path as written and the symlink-resolved path. The
  bash deny/ask scan understands POSIX shell syntax (wrappers, `sh -c`, `eval`, substitutions, git global options). With
  `--shell powershell` or `--shell cmd` it does not unwrap `iex`, `& { }`, `cmd /c` or `Remove-Item`, so a deny rule is weaker
  there; auto-allow stays safe (only plain commands of safe characters are allowed, for every shell). For untrusted work
  use the Docker guard: the container is the boundary, not the rules.
- **Guard git protection.** Do not rely on (summary):
  0. **Case-insensitive hosts (Windows, macOS):** the read-only `.git` mount is NOT airtight there. The workspace is mounted read-write, and `/workspace/.GIT` (another letter case) reaches the same host folder past the mount. Only native Linux is safe by mount alone. rex therefore snapshots the git control files at guard start (`.git/config`, `config.worktree`, `hooks/*` except `*.sample`, `info/*`, the `core.hooksPath` folder, a worktree gitfile) and compares them after EVERY guard call and before every git command of rex; on a change it writes the snapshot bytes back (added files are removed), stops the session's guard tools and prints a loud error naming the files. The check is always on (it is cheap) and rex says at start when the host file system is case-insensitive. A planted hook is thus on disk only between the container's write and the end of that one call. Not watched: `HEAD`, refs, objects and the index (they run nothing). A `git config` or `git push -u` that YOU run in another terminal during the session is reverted too; restart rex to accept it.
  1. Repositories with submodules or nested repos: guard mode refuses to start (use a clone without submodules, or local mode at your own risk). So does a symlinked `.git`, a `core.hooksPath` folder that does not exist yet (create it, for husky run the install step, or unset the setting) and a workspace whose scan hits the 50000-directory cap (nested repos cannot be ruled out; use a smaller `workspace_mount`).
  2. Renaming folders inside the workspace is not prevented.
  3. Every other workspace file is writable: a planted `.envrc`, `Makefile`, `package.json` script or IDE task still runs if you run it. **Hook managers are not covered:** pre-commit (`.pre-commit-config.yaml`, `repo: local`), lefthook (`lefthook.yml`), husky v4 (`package.json`) and husky scripts that call `npm` read their commands from ordinary workspace files, so your next `git commit` on the host runs whatever the container wrote there. At session end rex prints a warning when such files (`.pre-commit-config.yaml`, `lefthook.y*ml`, `.lefthook.y*ml`, `package.json`, `Makefile`, `.envrc`, `.husky/**`) changed; review the diff before you commit, or commit with `--no-verify`.
  4. Your own shell, the git tool in local mode and other host git users are outside the protection.
  5. `/local on` is **unguarded mode**: it turns the guard off for the session; to guard again, restart rex.
  - **Covered:** (1) a plain repo: the WHOLE `.git` directory is mounted read-only (hooks, config; on case-insensitive hosts see point 0); (2) a worktree gitfile: the gitfile, the gitdir it names and the common dir; (3) `core.hooksPath` of the repo config when it points inside the workspace, and for husky v9 (path ending in `_`) its parent `.husky` too; (4) at guard start the workspace is scanned (capped at 50000 directories; reaching the cap refuses the start) for `.gitmodules`, a gitlink in the index (`git ls-files -s`, mode 160000, run on the host with `core.fsmonitor=false`) and a nested `.git` file or folder: any of them refuses the start. A `.git` that appears below the root during the session (a nested repo planted by a command) is found by the same walk before each git command of rex and at session end, and is reported as a security error; it is not removed. Git writes (`add`, `commit`, `checkout`) are refused in the container: commits happen on the host. Before each host git command of the local git tool rex compares `.git` (real path, device and inode; for a symlinked `.git` also config and hook contents) with the state at the first guard start; ordinary host actions (`git config`, `git remote add`, installing a hook) do not trigger it. The write and edit tools deny `.git` (any depth, case-folded: `.Git` too) in every mode, and in guard mode also `.gitmodules`, the hooks folder and `.husky`. In local mode `.gitmodules` and `.husky` are ordinary files.
  - **Host git calls of rex itself** (git tool, orchestrator, sandbox) always run with `core.fsmonitor=false` and `core.hooksPath` pointing at nothing; `status` and `diff` also use `--ignore-submodules=all`. Commits in your own shell are left alone and still run the repository's hooks.
  - **NOT covered:** repositories with submodules or nested repos (guard mode refuses to start); renaming folders inside the workspace; a `.git` that does not exist when the guard starts (the host tool refuses it later); a repository created below the root during the session only until the next git command of rex or the end of the session (host tools that scan for nested repos, such as an IDE, can run its config before that); hook managers that read workspace files (point 3); a gitfile whose gitdir is a Windows path; config entries that name workspace scripts (filter drivers, `core.sshCommand` pointing into the repo); `-c diff.external`, `-c core.pager`, `-c core.editor` and `-c credential.helper` on the command line (not denied); `core.sshCommand` / `core.fsmonitor` / `core.hooksPath` through `-c` or `--config-env` and `GIT_CONFIG_*`, `GIT_DIR`, `GIT_WORK_TREE`, `GIT_COMMON_DIR` assignments are denied by the bash rules (best effort); a `core.hooksPath` set through an include; other host git users outside rex.
- **Size:** counted in paths, not bytes: `--allow-buffer N` > `AI_REX_ALLOW_BUFFER` > config
  `permissions.allow_buffer_size` > `1024`. Allowed `0..1000000`; `0` turns the buffer off ("always" then lasts for
  the session, as before). When it is full the least recently **used** entry is dropped; every allow decided by the
  buffer refreshes its entry.
- **Storage:** one small JSON file per workspace (named by a hash of the workspace path), version 1, written
  atomically (temporary file + rename) and merged with what another ai-rex process in the same workspace wrote.
  Where: `AI_REX_STATE_DIR/allow-buffer/` if set; else `<install folder>/state/allow-buffer/` (portable install,
  one-folder rule: deleting the install folder removes it; reinstalling keeps it); else, from a repo checkout,
  `<workspace>/.ai-rex/allow-buffer/` (with a `.gitignore` so it is never committed). A corrupt file is copied to
  `<file>.bak`, a warning is printed and the buffer starts empty. "Last used" times are written at most once a
  minute and at exit.
- **REPL commands:** `/allow list` (kind, last used, path), `/allow remove <path>` (all kinds; `/allow remove write
  <path>` for one), `/allow clear`, `/allow size [N]` (show, or change for this session; a smaller size drops the
  least recently used entries). `ai-rex --allow-buffer-list` prints the list and exits.
- **Speed:** a lookup walks the path's parent folders (dict lookups, O(depth)). Measured on Windows 11, Python 3.14:
  1,000,000 entries load in about 2 s (about 430 MB RAM), a lookup takes about 0.2 ms (mostly resolving the path on
  disk), adding an entry to a full 1,000,000 buffer rewrites the 120 MB file in about 3 s. At the default 1024
  entries all of this is instant.

The buffer is not a sandbox: an approved command can still write anywhere. For untrusted code use the Docker guard.

## Modes

| Situation | Mode |
|---|---|
| stdin is a terminal, no `-i` / `-f` | interactive REPL |
| `-i`, `-f`, or stdin is a pipe/file | one-shot: plain answer on stdout, exit |
| `--jsonl`, `--acp` | protocol bridges for the C++ TUI / the Qt GUI / the web front-end / editors (still read the config file) |

## Flags

Order of precedence everywhere: flag > environment variable > default. For the endpoint, highest first:
`--base-url`, `--port`, `AI_REX_BASE_URL` (or `LITELLM_BASE_URL`), `AI_REX_PORT`, then `http://127.0.0.1:4000`; a flag
always beats the environment, so `--port 4001` wins over `AI_REX_BASE_URL`.

| Flag | Meaning | Env fallback | Default |
|---|---|---|---|
| `-i`, `--input TEXT` | prompt text; piped stdin / `-f` content is attached after it | | |
| `-f`, `--input-file PATH` | read the prompt from PATH, `-` = stdin | | |
| `-o`, `--output PATH` | write the answer to PATH, `-` = stdout | | `-` |
| `--append` | append to `--output` instead of overwriting | | off |
| `-m`, `--model NAME` | model name | `AI_REX_MODEL` | `sonnet` |
| `-p`, `--port N` | port of the local gateway on 127.0.0.1 | `AI_REX_PORT` | `4000` |
| `--base-url URL` | gateway URL, wins over `--port` | `AI_REX_BASE_URL`, `LITELLM_BASE_URL` | `http://127.0.0.1:<port>` |
| `--provider P` | `auto`, `openai`, `anthropic`, `gemini` (shortcut for Google's OpenAI-compatible endpoint) | `AI_REX_PROVIDER` | `auto` |
| `--api-key-env NAME` | name of the env var that holds the key (a key value is never a flag) | | |
| `--system TEXT` / `@FILE` | extra system instructions | | |
| `--profile LAYERS` | instruction layers, e.g. `programming/java` (repeatable or comma-separated; `auto`, `base`), see "How the agent is instructed" | `AI_REX_PROFILE` | `auto` (detected from the workspace) |
| `--max-tokens N` | output token limit per model reply | `AI_REX_MAX_TOKENS` (native Anthropic adapter) | Anthropic native: 32000 for Sonnet/Opus, 8192 otherwise; else the endpoint's default |
| `--temperature X` | sampling temperature | | provider default |
| `--timeout S` | HTTP timeout in seconds (per read; one agent step through a gateway can take minutes) | `AI_REX_TIMEOUT` | `600` |
| `--no-tools` | plain chat, the model gets no tools | | tools on |
| `--shell S` | shell for the `bash` tool and `!` commands: `auto`, `bash`, `powershell`, `cmd`. `auto` = Windows: the shell recorded at install, else Git Bash, PowerShell, `cmd.exe`; Linux/macOS/BSD: the login shell (`SHELL`), else BSD `/bin/sh`, Linux `bash`/`sh`, macOS `zsh`/`bash`/`sh` (see "Which shell runs commands"). The banner, `/context`, the tool description and every result name the shell and its syntax | `AI_REX_SHELL`, config `tools.shell` (`rex.config` `[tools]`), then legacy `<install>\ai-rex.json` | `auto` |
| `--mcp-config PATH` | MCP servers from a JSON file (repeatable), see "MCP: using other tools" | `AI_REX_MCP_CONFIG` (paths, separated by `;` on Windows, `:` elsewhere) | |
| `--mcp NAME=COMMAND` | one inline MCP server (repeatable) | | |
| `--no-mcp` | ignore every MCP server, also those from the environment or `--config` | | |
| `--mcp-allow PATTERN` | run these MCP tools without asking (repeatable) | | ask |
| `--mcp-trust-readonly` | run MCP tools the server marks `readOnlyHint` without asking (sets `mcp.trust_readonly`) | `AI_REX_MCP__TRUST_READONLY=true`, config `mcp.trust_readonly` (`true`/`1`/`yes`/`on`) | ask |
| `--allow-buffer N` | size of the allow buffer in paths (entries), `0` = off, max `1000000`; see "Allow buffer" | `AI_REX_ALLOW_BUFFER`, config `permissions.allow_buffer_size` | `1024` (REPL / one-shot); off for `--config` / bridges unless set |
| `--allow-buffer-list` | print the allow buffer of the workspace (kind, last used, path) and exit | | |
| `--non-interactive` | never ask; a call that needs permission is denied | | asks if a terminal is attached |
| `--session ID` | one-shot: keep the conversation in session `ID` (created if new; letters, digits, `-`, `_`) | | |
| `--continue` | one-shot: continue the latest session started in this folder (new one if none) | | |
| `--local-tools` | run tools on the host behind the permission gate (automatic without Docker) | | |
| `--cwd`, `--workspace DIR` | run in DIR | | current folder |
| `--json` | one JSON object: `ok, model, response, tools, denied, error, session, seconds` | | plain text |
| `--stream` / `--no-stream` | print as it arrives / only when complete | | stream |
| `-v` / `-vv` | log tool calls / debug (endpoint, model) | | warnings |
| `-q`, `--quiet` | log errors only | | |
| `--log-file PATH` | logs to PATH instead of stderr | | stderr |
| `--log-format text\|json` | log line format | | `text` |
| `--version`, `-h` | version, help | | |

Logs never mix with the answer: the answer goes to stdout (or `-o`), logs to stderr (or `--log-file`).

Text handling: input (`-f`, stdin) is read as UTF-8 (a BOM is dropped). A `-f` file that is not UTF-8 is a usage
error (exit 2); stdin bytes that are not UTF-8 become U+FFFD. The answer is written as UTF-8 with `\n` (LF) line
ends, also on a Windows cp1252/cp1251 console and also to stdout. The `-o` file is opened on the first write, so a run
that fails before answering neither creates nor truncates it. A positional prompt (`ai-rex "question"`) uses the
older chat path and does not read stdin: use `-i` to attach piped text.

### Exit codes

`0` ok, `1` model or runtime error (one line on stderr, no traceback), `2` usage error (nothing to do, unreadable
file, unknown provider, missing key), `3` a tool call was denied by the permission rules (the answer is still
printed), `130` interrupted.

### Environment variables

| Variable | Use |
|---|---|
| `AI_REX_MODEL`, `AI_REX_PORT`, `AI_REX_BASE_URL`, `AI_REX_PROVIDER`, `AI_REX_TIMEOUT` | the fallbacks in the table above |
| `AI_REX_API_KEY` | key for any provider, except a rex.config backend that names its own `api_key_env` |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) | provider-specific keys (used when `AI_REX_API_KEY` is unset) |
| `LITELLM_BASE_URL`, `LITELLM_API_KEY` | older names, still honoured as fallbacks |
| `AI_REX_PROFILE` | instruction layers when `--profile` is not given |
| `AI_REX_MAX_TOKENS` | output token limit of the native Anthropic adapter when `--max-tokens` is not given |
| `AI_REX_ALLOW_BUFFER` | allow buffer size in paths when `--allow-buffer` is not given (0 = off) |
| `AI_REX_STATE_DIR` | folder for the allow buffer files (wins over the install folder and the workspace fallback) |
| `AI_REX_PERMISSIONS__DEFAULTS__READ=ask` | reads ask too (default: reads are allowed); the allow buffer then remembers read approvals |
| `AI_REX_PERMISSIONS_FILE` | file that keeps "allow always" answers across runs (default: this session only) |
| `AI_REX_<SECTION>__<KEY>` | any engine setting, e.g. `AI_REX_AGENT__MAX_STEPS=30`, `AI_REX_SESSION__DIR=D:\sessions` |
| `AI_REX_AGENT__MAX_STEPS`, `AI_REX_AGENT__TOOL_CHOICE`, `AI_REX_AGENT__OFFER_TOOLS` | the agent's step budget per request (default 60), its tool choice (`auto` default, `required`, `none`) and whether tools are offered at all (`true` default; `false` = plain chat); also rex.config `[agent] max_steps` / `tool_choice` / `offer_tools`, which these variables override; a bad value is a usage error (`ai-rex: agent setting: ...`) |

Keys are read only from the environment and are never printed or logged. Local kiko needs no key.

## How the agent is instructed

The system prompt is built from layers, general to specific: a base layer (work loop explore -> plan -> act ->
verify -> report, keep going until done, honesty, ask before destructive actions, answer in the user's
language), then `programming` (exploring code, using each tool, builds, tests, review report format), then a
stack leaf such as `programming/java` or `programming/python`. Layers are detected from the workspace root
(`pom.xml` -> Java, `pyproject.toml` -> Python, ...), chosen with `--profile` / `AI_REX_PROFILE` / an
`ai-rex-profile:` line in AGENTS.md, and you can add or override layers in `~/.config/ai-rex/agents/`, the install
folder's `agents/` or a trusted project's `.ai-rex/agents/`. `ai-rex profile` shows the tree and what is active,
`ai-rex profile show` the composed text. Details: [AGENT-PROFILES.md](AGENT-PROFILES.md).

On top come the skill index (built-in task skills `review-project`, `java-maven`, `python-project`,
`code-review`, `write-tests`, `debug`, `commit-pr`; `ai-rex skills` lists them) and AGENTS.md (template:
[AGENTS-TEMPLATE.md](AGENTS-TEMPLATE.md)).

What the model sees from tools: plain text, not JSON. Every result starts with one header line written by the
loop, `[result of fileops call <id>: ok; untrusted content below]` or `[result of ... : failed]`, so file or web
content that imitates `ERROR: ...` or `exit code: 0` cannot fake the real status. `fileops read` returns numbered
lines (`  12<TAB>code`), 2000 lines per call, `offset`/`limit` for ranges and a "read again with offset=N" note on
longer files (at most the first 16 MB of a file are read); a failed call reads `ERROR: ...`; shell results show
the exit code, stdout and stderr. `list`, `glob` and `grep` skip cache folders at any depth (`.git`,
`node_modules`, `__pycache__`, `.venv`, `.idea`, `.gradle`, `.mypy_cache`, `.pytest_cache`, ...) and build output
(`target`, `build`, `dist`) only at the workspace root or next to `pom.xml`, `build.gradle`, `package.json`,
`pyproject.toml` or `setup.py` (so `src/build/` stays visible); the result ends with
`(N entries in skipped folders hidden ...)`, and a skipped folder given as the path is listed normally. `grep` with
a file as the path searches that file.

Safety net: a reply whose tail is a tool call written as text (`{"tool_calls"...`, `<invoke ...>` starting a line,
outside a code block, with nothing but markup after it), or an empty reply right after tool results, is not taken
as the answer; the agent is told to continue (at most twice), and such text is held back while streaming. If it
still comes back after two reminders, it is shown with a warning instead of being lost. An answer that quotes the
markup and then goes on in prose (explaining the protocol) is a normal answer. A reply cut off at the output token
limit is reported (`response truncated ...` on stderr) and continued once: a half-written tool call is dropped and
the model is told to write large files in parts; cut-off text is continued and joined.

## MCP: using other tools

ai-rex speaks the Model Context Protocol (MCP) as a client, so it can use tools that other people wrote: a Jira
connector, a database reader, a company tool. A server is any program that talks MCP over stdin/stdout, or an
HTTP(S) endpoint (streamable HTTP). You never need Node; use whatever command the tool's author gives you.

**A config file** in the common `mcpServers` format (the same shape Claude Code and other clients use):

```
{"mcpServers": {
  "tickets": {"command": "python", "args": ["C:/tools/tickets_mcp.py"], "env": {"TICKET_URL": "https://t.example"}},
  "wiki":    {"type": "http", "url": "https://wiki.example/mcp", "headers": {"Authorization": "Bearer ${WIKI_TOKEN}"}}
}}
```

```
ai-rex --mcp-config C:\work\mcp.json -i "which tickets are open for me?"
ai-rex --mcp-config a.json --mcp-config b.json            # several files, later ones win per server name
```

`"type": "stdio"` is accepted (it is the default), `"type": "http"` or a plain `"url"` selects streamable HTTP.
`"disabled": true` skips a server. `${VAR}` and `${VAR:-default}` inside strings are filled from the environment
(keep tokens there, not in the file). Optional per server: `"timeout"` (seconds per request, default 60) and
`"startupTimeout"` (seconds for the handshake, default 5, or set `AI_REX_MCP_STARTUP_TIMEOUT` for all). SSE and
WebSocket transports are not supported and give a clear error.

**Inline**, no file: `--mcp NAME=COMMAND [ARGS...]` as one quoted word; it is split like a shell would but run
without a shell (no pipes, no `;`, no expansion):

```
ai-rex --mcp "tickets=python C:/tools/tickets_mcp.py --readonly" -i "list my tickets"
ai-rex --mcp "wiki=https://wiki.example/mcp" -i "find the deployment page"
```

**Environment:** `AI_REX_MCP_CONFIG` holds one or more config paths (separated by `;` on Windows, `:` elsewhere).
Order, later wins per server name: servers from `--config`, the environment, `--mcp-config`, `--mcp`.
`--no-mcp` ignores all of them. A wrong `--mcp-config` path or a malformed `--mcp` is a usage error (exit 2); a bad
path in the environment variable only prints a warning.

**Names.** A tool `ping` of server `tickets` is called `mcp__tickets__ping`. Server names use letters, digits, `-`
and single `_` inside the name: no `__` and no `_` at either end (so `--mcp-allow x` can never cover a server `x_`).
The same check applies to `--mcp`, config files and `--mcp-allow` patterns; a bad name is a usage error.

**Permissions.** MCP tools go through the same gate as the built-in ones. Without a rule every MCP call asks
(denied under `--non-interactive`), also tools the server marks `readOnlyHint`: that hint is the server's own
claim, so it is trusted only with `--mcp-trust-readonly` (or `AI_REX_MCP__TRUST_READONLY=true`); then such tools run
without asking (a `deny` rule still wins). Allow more with `--mcp-allow`: `--mcp-allow tickets` (all tools of the server),
`--mcp-allow tickets__create_*` (a glob) or a full name. Rules in a `--config` file work as well, for example
`permissions.deny: ["mcp__tickets__delete_*"]`. Use `--mcp-trust-readonly` only with servers you trust. Output of an MCP tool is treated as untrusted data: control and bidi characters are removed and it is cut at
100,000 characters; it is never executed. Tool descriptions from a server are cleaned the same way and cut at 2000
characters (they go into the system prompt). HTTP servers: redirects are refused (urllib would send the configured
`Authorization` header to the new host; configure the final URL) and a reply over 8 MB is refused. An unset `${VAR}`
without a default prints one warning and becomes an empty value.

**Lifecycle.** Servers start when the agent starts working (not while flags are parsed), one after the other, and
are stopped at exit (the whole process tree on Windows). A server that is missing, slow or crashing prints one line
to stderr, for example `ai-rex: MCP server 'wiki' skipped: ... timed out after 5s`, and the session goes on without
it. `--no-tools` removes the built-in tools only; MCP servers you named explicitly stay available.

**REPL.** `/mcp` lists the configured servers, whether they are connected, and their tools (`[read-only]` marks
the server-annotated ones). Before the first message the servers are not started yet.

Not supported: MCP resources and prompts (tools only), SSE/WebSocket transports, OAuth login to remote servers
(pass a token in `headers` instead).

## Providers

The engine's internal shape is the OpenAI chat shape; adapters map it.

| Provider | Wire format | Covers |
|---|---|---|
| `openai` (default) | `<base>/chat/completions` (a bare host gets `/v1`), SSE streaming, tool calls | kiko, LiteLLM proxy, OpenAI, NVIDIA NIM, vLLM, Ollama, llama.cpp, OpenRouter |
| `anthropic` | native `/v1/messages` (x-api-key, content blocks, tool_use/tool_result) | api.anthropic.com |
| `gemini` (shortcut) | not a wire format: the `openai` wire format against `https://generativelanguage.googleapis.com/v1beta/openai/` | Google Gemini |

How to connect to each backend: [CONNECTING-MODELS.md](CONNECTING-MODELS.md).

Decision: kiko (an external gateway, not bundled) serves Anthropic models (`opus`, `sonnet`, `haiku`) over the OpenAI-compatible API, so the native
Anthropic path is **not needed for kiko**; it exists for people calling Anthropic directly. `auto` picks
`anthropic` only when the base URL host is `anthropic.com`, otherwise `openai`. The native Anthropic provider
defaults to the public URL and the model `claude-sonnet-5-5`; `-m` picks another one.

**Gemini (changed in cleanup step 6).** The native Gemini adapter is removed (policy: upstream OpenAI chat-completions
format only). `--provider gemini` (or `AI_REX_PROVIDER=gemini`, or `provider = gemini` in `rex.config`) is kept as a
shortcut: it selects the `openai` wire format with base URL `https://generativelanguage.googleapis.com/v1beta/openai/`
(an old bare `https://generativelanguage.googleapis.com` is upgraded to that), default model `gemini-3.8-flash`, and
the key from `GEMINI_API_KEY`, else `GOOGLE_API_KEY` (else `AI_REX_API_KEY` / `LITELLM_API_KEY`; none is an error
naming both). An explicit `--base-url` is kept as given. `auto` never selects a Gemini wire: a `googleapis.com` URL is
OpenAI-compatible. Only a raw `liteLLM.provider: gemini` in a YAML `--config` file is refused, with an error that
names the new form. The REPL uses the same adapters as one-shot runs. The native Anthropic adapter refuses HTTP redirects
(urllib would resend the key to the new host; use the final URL as base URL) and stop a reply over 64 MB. The
Anthropic adapter asks for 32000 output tokens for Sonnet/Opus models (8192 for others) unless `--max-tokens` /
`AI_REX_MAX_TOKENS` / `liteLLM.max_tokens` says otherwise. The provider name is case-insensitive (`Anthropic` works);
an unknown name is a usage error, also from a `--config` file, and a config file without a base URL, key or model
gets the same defaults as the environment path (public URL, `ANTHROPIC_API_KEY`, default model).

**Claude CLI gateway and your CLAUDE.md.** When ai-rex talks to `scripts/claude_cli_gateway.py`, the gateway runs
the `claude` CLI. If that CLI offers `--safe-mode`, the gateway uses it and no user customization is loaded. If it
offers only `--setting-sources` (no `--safe-mode`), your user-level `~/.claude/CLAUDE.md` and user settings are
loaded into **every** request (the gateway prints a note at startup); keep private notes out of that file or use a
CLI with `--safe-mode`. How the gateway emulates tool calls (retry, bare JSON answers, quoted markup, untrusted
text, model names) is described in [CLAUDE-CLI-GATEWAY.md](CLAUDE-CLI-GATEWAY.md).

```
# local kiko (default: http://127.0.0.1:4000, model sonnet)
ai-rex -i "say OK" -m haiku

# LiteLLM proxy elsewhere
set AI_REX_BASE_URL=http://litellm.example:4000 & set AI_REX_API_KEY=sk-...  & ai-rex -i "hi" -m gpt-4o

# OpenAI directly
set OPENAI_API_KEY=sk-... & ai-rex --base-url https://api.openai.com -m gpt-4o -i "hi"

# Anthropic native
set ANTHROPIC_API_KEY=sk-ant-... & ai-rex --provider anthropic -m <model> -i "hi"

# Gemini (OpenAI-compatible endpoint; the shortcut fills URL, model and key variable)
set GEMINI_API_KEY=... & ai-rex --provider gemini -i "hi"

# the same, spelled out (the path is used as given)
set GEMINI_API_KEY=... & ai-rex --base-url https://generativelanguage.googleapis.com/v1beta/openai/ --api-key-env GEMINI_API_KEY -m <model> -i "hi"

# pipes and files
type notes.txt | ai-rex -i "summarise in 3 bullets" --no-tools -o summary.md
ai-rex -f prompt.txt --json --non-interactive
```

(Windows `cmd` syntax; in Git Bash use `VAR=value ai-rex ...`.)

## Not done yet

`--session` / `--continue` in the interactive REPL (one-shot only for now), `--allow` / `--deny` rule shortcuts
(use `--config` with permission rules for now),
and the recorded-fixture contract tests use hand-written fixtures in the documented wire shape rather than captures
from the live services.
