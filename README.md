<!--
Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
LLM: nvidia nemotron ultra, claude-opus-5-5, claude-sonnet-5-5
Licensed under MIT License
-->

# ai-rex (Runtime AI)

A Claude Code-like coding agent for any OpenAI-compatible model endpoint (kiko, LiteLLM, a provider), written in the
Python standard library only (plus `kikolib` and `py-vision-free` from PyPI, which every install carries), with tool execution in a Docker guard
container by default.

## The way you use rex (four steps)

1. **Get rex.** Download it and unpack it into the folder `~/rex` (Windows: `%USERPROFILE%\rex`). Status: works.
2. **Look at your machine:** `rex auto` (also `rex autodiscovery`) finds out what is on your computer (your tools,
   Java, Python and editor versions, Sonar, databases, containers and WSL, your language and terminal, and the AI
   server kiko) and tells you what is missing. It searches your `~/tools` folder first, then `PATH`, the registry and
   the usual folders, and saves the result to the inventory in rex's state folder. The installer runs it once at
   the end; `rex sysinfo` is the quick version of the same engine. Status: works (P0 tools; `--all` adds P1).
3. **Set it up:** `rex wizard` will let you allow or deny rex's tools (bash, file write, git, web fetch, MCP, ...) and
   install plug-ins through the plug-in host, using what the inventory says is possible.
   Status: not implemented yet.
4. **Work.** Use `rex cli` (text window), `rex ui` (desktop window) or `rex web` (in the browser). `rex rt` is the
   plain prompt, also for scripts. Status: `rex rt` works; `rex cli` works: chat; menus partly not implemented yet; `rex ui` not implemented yet; `rex web`
   works: the browser UI on 127.0.0.1 (rex web --help).

> **Renamed to `ai-rex`.** The command, package, config dir (`~/.config/ai-rex`) and env prefix (`AI_REX_`) changed
> to avoid a clash with the Perl tool Rex on Linux. Old names still work as fallbacks. See
> [docs/RENAME-AI-REX.md](docs/RENAME-AI-REX.md).

## Modes

Every way to get help lists all modes with the same honest status: `rex help` (all modes), `rex help MODE` (one
mode), the man page [docs/man/rex.1](docs/man/rex.1) (`man ai-rex` on Linux and macOS after `./install.sh`; `man rex` too when no other `rex` page is installed) and, on
Windows, [docs/WINDOWS.md](docs/WINDOWS.md).

| Mode | What it is | Status | Command |
|---|---|---|---|
| rt | the ai-rex engine and its interactive prompt | works | `rex rt [ARGS]` |
| cli | the terminal UI (chat, menus, panels) | works: chat; menus partly not implemented yet | `rex cli` |
| autodiscovery | find the tools on this machine and save them (long name: rex autodiscovery) | works: P0 tools (--all adds P1); saves to the inventory | `rex auto (autodiscovery)` |
| wizard | allow/deny rex tools and install plug-ins via the plug-in host | not implemented yet | `rex wizard` |
| ui | the desktop window | not implemented yet | `rex ui` |
| web | the browser UI | works: the browser UI on 127.0.0.1 (rex web --help) | `rex web` |
| llmproxy | serve rex's models as an OpenAI-compatible endpoint | not implemented yet | `rex llmproxy [--port N] [--host H]` |
| mcp-server | serve rex's tools to any MCP client | not implemented yet | `rex mcp-server [--port N] [--stdio]` |
| doctor | which modes work on this machine and why | works | `rex doctor` |
| sysinfo | quick check of this machine, updates the inventory | works: quick check, updates the inventory | `rex sysinfo [--json]` |
| help | this text, or the help of one mode | works | `rex help [MODE]` |

## Serving rex to other programs (planned: llmproxy and mcp-server)

Both modes are not built yet; this is what they will do and what you must know. Designs:
[llmproxy](docs/design/2026-12-13-rex-llmproxy.md), [mcp-server](docs/design/2026-12-13-rex-mcp-server.md).

- **Local use (default).** `rex llmproxy --port 4500` will serve your models on `http://127.0.0.1:4500/v1`; `rex mcp-server
  --stdio` (or `--port N`) will serve your tools. Both will listen on this computer only and ask for a token. The token will be made
  on first start and kept in rex's `state/` folder (readable by you only); `rex llmproxy --show-token` will be the one
  command that prints it. `--no-auth` will switch the token off, and will be accepted ONLY with a local address.
- **Use from another computer.** `--host 0.0.0.0` (or a network address) will always need the token; the client will send
  `Authorization: Bearer <token>`. There will be no encryption in rex itself: use an SSH tunnel
  (`ssh -L 4500:127.0.0.1:4500 host`, and keep rex on 127.0.0.1) or a reverse proxy with TLS.
- **Risks, in plain words.** Whoever has the token will use your model keys (llmproxy: your money and quota) or your files
  (mcp-server). Over plain HTTP the token and your prompts can be read on the network. mcp-server will offer read-only
  file tools by default; writing and running commands will need `--allow-write` / `--allow-shell`, will be refused over a
  network address, and will still pass rex's own permission rules (a question that rex would ask you will be answered "no").
  Never share a token in chat or mail; delete the file in `state/` to change it.

## What works today

- **`ai-rex` command:** interactive REPL, one-shot runs and unix pipes (`-i`, `-f`, stdin), configured by flags and
  environment variables only. Reference: [docs/AI-REX.md](docs/AI-REX.md).
- **Agent loop** (ReAct, streaming, tools always offered to the model), automatic context compaction at 90% of the
  model window (capped at `cli.compact_max_tokens`, 400k), sessions (`--session`, `--continue`, one-shot).
- **Tools:** file read/list/glob/grep, exact-match edit with read-before-edit hash check, bash (Git Bash on Windows),
  git, web fetch, web search (engines need their own keys), Mermaid diagrams (needs merman), MCP client tools.
- **Safety:** Docker guard (read-only root, no capabilities, network off by default), permission rules
  (allow / ask / deny, roles, allow buffer; bash allowed / denied lists as text files; secret files such as `.env` and keys ask before they are read), environment scrubbing for local tools, a git-push block (a guard rail,
  not a boundary).
- **Instructions:** layered profiles, skills, `AGENTS.md` (project files only in a trusted workspace).
- **Protocols for other programs:** JSON-lines bridge (`--jsonl`, used by the C++ TUI, the Qt GUI, the web front-end) and ACP for editors
  (`ai-rex acp`). See [docs/PROTOCOLS.md](docs/PROTOCOLS.md).
- **In-process API:** `ai_runtime_rex.api.Agent` (run / stream / reset / close) for embedding in Python programs.

Not done or only partial (honest list): sub-agents from a session (the `task` tool; they exist only in the
Python API, `ai_runtime_rex.extras`, with the limits named in the changelog under 0.5.1) and the orchestrator pipeline,
`--session` in the interactive REPL, ACP permission questions (answered *deny*) and `session/load`. The open work
is planned in [docs/plans/2026-11-29-cleanup-plan.md](docs/plans/2026-11-29-cleanup-plan.md) and the target
architecture in [docs/design/2026-11-28-rex-architecture.md](docs/design/2026-11-28-rex-architecture.md).

## Install

Needs Python 3.12 or newer (the installers need no pip) and an OpenAI-compatible endpoint that you run
or subscribe to; kiko is a separate program and is not bundled. Step by step:
[docs/CONNECTING-MODELS.md](docs/CONNECTING-MODELS.md). **Windows needs Git Bash** (Git for Windows): with local
tools every command runs through `bash -c`, never `cmd.exe`.

> Do not install `ai-rex` and `lib-runtime-rex` into the same environment: both ship `ai_runtime_rex`. The `ai-rex` wheel already contains `lib_runtime_rex`.

### Install and run

Install once, then type `rex` from any folder (a project open in the IntelliJ or VS Code terminal, a plain
terminal):

```
python scripts\install_ai_rex.py %USERPROFILE%\apps\ai-rex --path     # Windows (cmd; PowerShell: $env:USERPROFILE)
./install.sh                                                     # Linux, macOS, FreeBSD
```

```
rex rt                  # the prompt (rexlib.cli): /help /tools /cost /model /quit
rex rt -i "hello"       # the engine: exactly "ai-rex -i hello" (same output, exit code, pipes)
rex doctor              # which modes work on this machine and why
rex                     # short help (also: rex help, rex --version)
```

`rex ui` and `rex web` are not built yet (one line, exit code 2). `ai-rex` keeps working as before; `rex rt ARGS` is
the same program (a bare `rex rt` is the smaller rexlib prompt, `ai-rex` alone the full one). The install folder holds `ai-rex` and `rex` (`.cmd` on Windows) with the same Python and `lib/`.

PATH: on Windows `--path` adds the install folder to your user PATH (HKCU `Environment`, only if missing; no
`setx`), `--no-path` never touches it, and without either the installer asks once (no question and no change when
it runs without a terminal). Uninstall takes off only the entry it added. On Linux/macOS `install.sh` writes the
wrappers `~/.local/bin/ai-rex` and `~/.local/bin/rex`. **IDE terminals** (IntelliJ, VS Code) inherit PATH from the
IDE: restart the IDE once after the install, then `rex` works in every project's terminal.

`rex doctor` checks: terminal present (use `rex rt` in pipes and scripts), display present (else
no `rex ui`: use `rex rt`), py-vision-free found, `rex.config` found, backend reachable (kiko listens
on 127.0.0.1:4000).

Linux, macOS, FreeBSD (POSIX `sh`, no pip, no venv):

```sh
./install.sh                          # into ~/.local/share/ai-rex, wrappers ~/.local/bin/ai-rex and rex
ai-rex --show-config                  # settings in effect and where each one comes from
./uninstall.sh                        # removes the folder and the wrappers
```

The installer first lists traces of older installs and removes them after one y/N question (`--yes`, `--keep-old`);
Docker images are listed, never removed. Settings live in `<install>/rex.config`, made from `rex.config.example`
only when missing. Another folder: `./install.sh /opt/ai-rex`.

Windows (portable, one folder; the only thing outside it is the optional user PATH entry):
`python scripts\install_ai_rex.py <folder> [--path | --no-path]`; run the folder's `uninstall.cmd` to uninstall (it
also takes the PATH entry off; deleting the folder by hand leaves the entry). From a checkout without installing: `ai-rex.cmd` (Windows) or
`./ai-rex` (Linux/macOS). Details: [docs/AI-REX.md](docs/AI-REX.md) "Install and run".

Every install carries `kikolib` (with `py-vision-free`, the TUI library, one of the two libraries ai-rex needs besides the standard library) itself: the
installers, the Windows zip and the .deb unpack the pinned wheel `kikolib==0.3.1` from PyPI, downloaded once at
install or build time into `build/kikolib-wheel/` (git-ignored, checksum-pinned; later runs work offline, and an
offline machine can get the wheel put there by hand). `pip install` of the ai-rex wheel takes `kikolib>=0.3.1,<0.4`
as a normal dependency. From a checkout without installing, ai-rex uses a pip-installed kikolib
(`python -m pip install "kikolib>=0.3.1,<0.4"`, user site or a venv) or else imports the cached pinned wheel from
`build/kikolib-wheel/` (fetch it once: `python scripts/kikolib_wheel.py path`); with neither it says so.

From a checkout without installing, `rex` / `rex.cmd` at the repository root take the same words as the installed
`rex` (`rex rt`, `rex doctor`, `rex help`): `.\rex rt` (cmd/PowerShell) or `./rex rt` (Git Bash).

Docker guard image (the secure default for tool execution):

```sh
docker build -t ai-rex-guard:latest .
```

Without Docker, `--local-tools` runs tools on the host behind the permission gate; use it only for trusted
workspaces. `--dangerously-skip-permissions` (with `--local-tools` only) answers every permission question
with yes; deny rules stay ([docs/USAGE.md](docs/USAGE.md#skipping-permission-prompts-dangerous)). Linux notes (docker group, uid, network): [docs/guard-docker.md](docs/guard-docker.md).

## Quick start

```sh
ai-rex -i "Reply with the single word OK" --no-tools        # one-shot
git diff | ai-rex -i "review this diff in 5 bullets"         # pipe
ai-rex                                                      # interactive REPL in the current folder
ai-rex --base-url http://127.0.0.1:4000 -m sonnet           # pick endpoint and model
```

REPL commands: `/help`, `/model <name>`, `/models`, `/context`, `/reset`, `/allow`, `/doctor`, `/exit`; a line
starting with `!` runs in the local shell and is never sent to the model.

## Documentation

| Page | What |
|---|---|
| [docs/AI-REX.md](docs/AI-REX.md) | The `ai-rex` command: modes, every flag and variable, exit codes, files it touches, MCP, providers |
| [docs/WINDOWS.md](docs/WINDOWS.md) | rex on Windows: install, PATH, all modes with status, uninstall |
| [docs/man/rex.1](docs/man/rex.1) | The man page of `rex` (modes with status, files, environment, exit status) |
| [docs/CONNECTING-MODELS.md](docs/CONNECTING-MODELS.md) | kiko, LiteLLM, direct providers, `rex.config` |
| [docs/USAGE.md](docs/USAGE.md) | Install details, REPL, one-shot, guard, diagrams, skills, `AGENTS.md`, config file and permission rules |
| [docs/PROTOCOLS.md](docs/PROTOCOLS.md) | JSON-lines bridge (`--jsonl`) and ACP (`ai-rex acp`) |
| [docs/CLAUDE-CLI-GATEWAY.md](docs/CLAUDE-CLI-GATEWAY.md) | `scripts/claude_cli_gateway.py`: the logged-in `claude` CLI as an OpenAI-compatible endpoint |
| [docs/AGENT-PROFILES.md](docs/AGENT-PROFILES.md) | Layered agent instructions (profiles) |
| [docs/design/STATUS.md](docs/design/STATUS.md) | Status of the design plans: [tools and plugins](docs/design/2026-11-30-tools-and-plugins-plan.md), [sub-agents](docs/design/2026-11-30-subagents-plan.md) |
| [TESTING.md](TESTING.md) | How to run every test suite |
| [RELEASE.md](RELEASE.md) | Debian package and Windows zip |
| [docs/INDEX.md](docs/INDEX.md) | Every document, with reading order and status |

## Project layout

```
ai_runtime_rex/       the package (one version source: ai_runtime_rex/__init__.py):
                      core/ (engine: agent, llm, tools, permissions, guard, mcp, acp, ...),
                      runtime/ (env/rex.config resolution, providers, embed facade), api.py (Agent facade),
                      extras/ (optional layers, never imported by core: orchestrator/ sub-agent orchestration,
                      rex.py legacy REX facade, permissions/ old role-based permission system)
runtime/              the command-line app (`python -m runtime` = `ai-rex`); kept as a stable module name
                      (__main__ = main + dispatch + REPL loop; cli_args, setup, repl_commands, repl_helpers, repl_state)
guard/                code that runs inside the Docker guard container (Dockerfile at the repo root)
native/               optional C++ helper (ctypes) with a pure-Python fallback; not needed to run (native/README.md)
packaging/            Debian and Windows zip builds (packaging/vendor/pkgkit: pinned zip builder)
scripts/, tools/      installer (+ kikolib_wheel.py: the pinned kikolib wheel), Claude CLI gateway, test runner,
                      header check
tests/                pytest suites (fakes, no network, no Docker needed)
docs/                 documentation; start at docs/INDEX.md
```

## Development

Work on a branch, add tests with the code, run the whole suite ([TESTING.md](TESTING.md):
`python tools/run_tests.py` inside a venv with pytest and kikolib), commit locally after each finished step. Production code
uses the standard library plus kikolib and py-vision-free only; pytest is a dev tool. Design changes go into `docs/design/` or `docs/plans/` first.

## AI authorship

Code here is largely written by AI models under the author's direction.

- Each source file's `AI models:` header line lists the models that wrote or edited it.
- Each AI-written commit carries a trailer `AI-Models: <ids>`.
- Unknown history is marked as such (`AI models: unknown (before 2026-11-24)`).
- `python -I tools/check_ai_header.py` fails if a file with an `Author:` header has no `AI models:` line.

## License

MIT

## Roadmap

- Cleanup before the `rex` TUI: [docs/plans/2026-11-29-cleanup-plan.md](docs/plans/2026-11-29-cleanup-plan.md)
- Target architecture (library + thin apps): [docs/design/2026-11-28-rex-architecture.md](docs/design/2026-11-28-rex-architecture.md)
- The `rex` TUI: [docs/design/2026-11-28-rex-tui.md](docs/design/2026-11-28-rex-tui.md)
- IDE side panels: [docs/TODO-IDE-PANELS.md](docs/TODO-IDE-PANELS.md); browser UI: [docs/TODO-WEB-UI.md](docs/TODO-WEB-UI.md)
- Independent reviews: [docs/REVIEW-PROCEDURE.md](docs/REVIEW-PROCEDURE.md)

## Settings (rex.config)

One INI file, `rex.config` in the install folder (or `AI_REX_CONFIG`). The same reader serves `rex cli`, later `rex ui` and `rex web`. Besides `[backend]`, `[tools]`, `[permissions]` and `[agent]` there is a `[ui]` section, all keys optional: `language` (default: your detected language), `theme` (`classic`), `hide_unbuilt` (`yes` leaves the "not implemented yet" menu items out; default `no`) and `about_extra` (one line for the About box). The model and backend in the status line come from `[backend]`. Options > Settings in `rex cli` shows these values (editing is not implemented yet). The inventory (`inventory.db`) lives in rex's state folder, never in a repository.
