<!--
SPDX-License-Identifier: MIT
Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-sonnet-5-5
-->

# rex on Windows

Short steps for Windows 10 and 11. Linux and macOS: see the README and `man ai-rex`.

## The way you use rex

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
   not implemented yet in this release; being built on branch feat/web.

## Install (portable, one folder)

1. Install Python 3.12 or newer and Git for Windows (Git Bash; the tools of rex run commands through it).
2. Open a command window (cmd) in the downloaded rex folder and run:
   `python scripts\install_ai_rex.py %USERPROFILE%\apps\rex --path`
3. rex now lives in `%USERPROFILE%\apps\rex`. Nothing else is written (no registry, no installer); `--path` adds that
   folder to your user PATH. Without `--path`, call `%USERPROFILE%\apps\rex\rex.cmd` by its full path.
4. Open a NEW command window and check: `rex --version`, then `rex help`.

## The commands

- `rex.cmd` is the `rex` command. `ai-rex.cmd` is the engine alone (`rex rt ARGS` is the same as `ai-rex ARGS`).
- `rex.config` in the install folder holds your settings (created once, never overwritten). `state\` holds history
  and sessions.
- The AI server kiko normally listens on `127.0.0.1:4000`. Start it first, or set `[backend]` in `rex.config`.
  `rex doctor` tells you whether it answers.
- cmd or Git Bash: both work. Inside Git Bash type `rex` too (it finds `rex.cmd`).
- `rex cli` needs a real terminal: use Windows Terminal (not an IDE "run" window, not a pipe).
  In the chat: Enter sends, Alt+Enter starts a new line, Esc or Ctrl+C stops the running answer, `/exit` or Alt-X
  leaves (the engine child stops with the window). A permission question opens a box (Esc = Deny).
- Key names only: set `KIKO_API_KEY` in your environment; never write a key into `rex.config`.

## All modes and their status

| Mode | What it is | Status | Command |
|---|---|---|---|
| rt | the ai-rex engine and its interactive prompt | works | `rex rt [ARGS]` |
| cli | the terminal UI (chat, menus, panels) | works: chat; menus partly not implemented yet | `rex cli` |
| autodiscovery | find the tools on this machine and save them (long name: rex autodiscovery) | works: P0 tools (--all adds P1); saves to the inventory | `rex auto (autodiscovery)` |
| wizard | allow/deny rex tools and install plug-ins via the plug-in host | not implemented yet | `rex wizard` |
| ui | the desktop window | not implemented yet | `rex ui` |
| web | the browser UI | not implemented yet in this release; being built on branch feat/web | `rex web` |
| llmproxy | serve rex's models as an OpenAI-compatible endpoint | not implemented yet | `rex llmproxy [--port N] [--host H]` |
| mcp-server | serve rex's tools to any MCP client | not implemented yet | `rex mcp-server [--port N] [--stdio]` |
| doctor | which modes work on this machine and why | works | `rex doctor` |
| sysinfo | quick check of this machine, updates the inventory | works: quick check, updates the inventory | `rex sysinfo [--json]` |
| help | this text, or the help of one mode | works | `rex help [MODE]` |

`rex help` and `rex help MODE` show the same list. There is no man page on Windows: `rex help` shows the same text, and this file is the long form.

## Serving rex to other programs (planned: llmproxy and mcp-server)

Both modes are not built yet; this is what they will do and what you must know. Designs:
[llmproxy](design/2026-12-13-rex-llmproxy.md), [mcp-server](design/2026-12-13-rex-mcp-server.md).

- **Local use (default).** `rex llmproxy --port 4500` will serve your models on `http://127.0.0.1:4500/v1`; `rex mcp-server
  --stdio` (or `--port N`) will serve your tools. Both will listen on this computer only and ask for a token. The token will be made
  on first start and kept in rex's `state\` folder (readable by you only); `rex llmproxy --show-token` will be the one
  command that prints it. `--no-auth` will switch the token off, and will be accepted ONLY with a local address.
- **Use from another computer.** `--host 0.0.0.0` (or a network address) will always need the token; the client will send
  `Authorization: Bearer <token>`. There will be no encryption in rex itself: use an SSH tunnel
  (`ssh -L 4500:127.0.0.1:4500 host`, and keep rex on 127.0.0.1) or a reverse proxy with TLS.
- **Risks, in plain words.** Whoever has the token will use your model keys (llmproxy: your money and quota) or your files
  (mcp-server). Over plain HTTP the token and your prompts can be read on the network. mcp-server will offer read-only
  file tools by default; writing and running commands will need `--allow-write` / `--allow-shell`, will be refused over a
  network address, and will still pass rex's own permission rules (a question that rex would ask you will be answered "no").
  Never share a token in chat or mail; delete the file in `state\` to change it.

## Uninstall

Run `%USERPROFILE%\apps\rex\uninstall.cmd`. It deletes the folder and the PATH entry it added.

## Settings and the inventory

`rex.config` (in `%USERPROFILE%\apps\rex`) has a `[ui]` section for `rex cli`, later `rex ui` and `rex web`; all keys are optional:
`language`, `theme` (`classic`), `hide_unbuilt` (`yes` leaves the "not implemented yet" menu items out) and `about_extra`. Options >
Settings shows them (editing is not implemented yet). `rex auto` and `rex sysinfo` save the machine inventory to
`%USERPROFILE%\apps\rex\state\inventory.db`; the search order is your `%USERPROFILE%\tools` folder first, then `PATH`, the registry and the
usual folders.

Sources: `ai_runtime_rex/cli/launch.py` (STATUS, PLANNED), `ai_runtime_rex/cli/helptext.py`, `scripts/install_ai_rex.py`,
`rex.cmd`, `uninstall.cmd` in this repository, 2026-12-13.
