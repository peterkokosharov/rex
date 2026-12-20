<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
Licensed under MIT License
-->

# Using ai-rex: REPL, one-shot, tools, skills, instructions, configuration

Moved from the README on 2026-11-29 (cleanup step 1). The flag and environment reference of the `ai-rex` command is
[AI-REX.md](AI-REX.md); connecting a model is [CONNECTING-MODELS.md](CONNECTING-MODELS.md). Examples below that
start `python3 -m runtime` from a checkout work the same with the installed `ai-rex` command.

## Install details (prerequisites, Linux / macOS installer)

- Python 3.12+ (the Windows zip installer and install.sh refuse older versions; CI tests 3.12 and 3.14; stdlib-only runtime plus `kikolib`, which the installers, the zip and the .deb carry themselves (the pinned PyPI
  wheel, downloaded once into `build/kikolib-wheel/`, offline afterwards); no pip/venv required for basic CLI. A
  checkout run without installing needs `python -m pip install "kikolib>=0.3.1,<0.4"` (user site or venv) or the
  cached wheel (`python scripts/kikolib_wheel.py path` once))
- **Windows: Git Bash is required** (install Git for Windows from https://git-scm.com/download/win). With
  `--local-tools` rex runs every bash command with Git Bash (`bash -c`), never with cmd.exe; if Git Bash is not
  found the bash tool answers "rex needs Git Bash on Windows: install Git for Windows from
  https://git-scm.com/download/win". Linux and macOS use `bash` (or `/bin/sh`).
- An OpenAI-compatible endpoint that you run or subscribe to (kiko gateway, LiteLLM, a provider). kiko is a separate program and is not bundled with ai-rex. Step-by-step: [CONNECTING-MODELS.md](CONNECTING-MODELS.md).

Example with a local kiko-lite endpoint:

```bash
curl http://127.0.0.1:5000/health
curl http://127.0.0.1:5000/v1/models
```

### Linux / macOS (install.sh)

Needs only `python3` 3.12 or newer (no pip, no venv) and POSIX `sh`; also works on FreeBSD.

```sh
./install.sh                          # into ~/.local/share/ai-rex, wrapper ~/.local/bin/ai-rex
ai-rex --show-config                  # settings in effect and where each one comes from
ai-rex -i "Reply with the single word OK" --no-tools
ai-rex                                # interactive REPL
./uninstall.sh                        # removes the folder and the wrapper
```

- First the installer lists traces of older installs (`~/.config/ai-rex`, hand-made wrappers `~/.local/bin/ai-rex`,
  `ai-rex-acp`, `rx`, `~/.cache/ai-rex`, ...) and removes them after one y/N question (default N; `--yes` for
  scripts, `--keep-old` to skip). A wrapper is removed only when its content shows it runs ai-rex. Docker images
  are listed, never removed. `./uninstall.sh` asks the same question.
- Settings: `~/.local/share/ai-rex/rex.config`, made from `rex.config.example` only when missing (never overwritten).
  The login shell (`$SHELL`) is recorded in its `[tools]` section. See
  [CONNECTING-MODELS.md](CONNECTING-MODELS.md#using-rexconfig).
- After installing it runs `ai-rex --show-config`, checks that the configured endpoint answers (kiko:
  `127.0.0.1:4000`) and, only when `docker` is present, whether the guard image `ai-rex-guard:latest` is built. A
  missing endpoint or image is reported, it does not fail the install.
- If `~/.local/bin` is not on your PATH the installer prints the exact line to add to your shell profile.
- Another folder: `./install.sh /opt/ai-rex` and `./uninstall.sh /opt/ai-rex`. Everything ai-rex writes stays in
  that folder (`state/` holds history, sessions and the allow buffer); see "Files ai-rex touches" in
  [AI-REX.md](AI-REX.md). Upgrade in place (same folder) to keep `state/` (remembered permissions) and `rex.config` (`[tools]` holds the shell choice; older installs: `ai-rex.json`);
  a new folder does not carry them over.

## Run CLI (REPL)

```bash
cd /tmp/ai-rex   # or the repo root
AI_REX_LITELLM__BASE_URL=http://127.0.0.1:5000 \
AI_REX_LITELLM__API_KEY=dummy \
AI_REX_LITELLM__MODEL=gemini-lite \
python3 -m runtime
```

REPL commands: `/help`, `/model <name>`, `/models`, `/timeout [N]` (HTTP timeout per model step, default 600 s), `/context`, `/reset`, `/clear`, `/verbose on|off`, `/local on|off`, `/doctor`, `/exit` (`/quit`, `/q`).

### Context between requests

The REPL keeps one `AgentLoop`, so every prompt sees the previous user and assistant messages. `/reset` starts a fresh
context; `/clear` only clears the screen. Step budgets and interrupt flags are per-request, so a long first task or a
Ctrl+C cannot block the next prompt.

A failed or timed-out step prints one error line and keeps the conversation; a line that looks like the `ai-rex` launch command (or starts with `--`) is not sent to the model. Use `/context` to see the estimated token count, the selected model's window and the auto-compact threshold.

### Shell escape in the prompt

A line starting with `!` runs directly in the local shell — it is never sent to the model:

```
! pwd
! git status --short
! /bin/bash -c 'ls -la && git log -1 --oneline'
! /bin/bash pwd          # shorthand for /bin/bash -c pwd
```

Exit codes are reported as `[shell: exit N]` on stderr. `/shell <command>` does the same thing as a slash command.
`cli.shell_timeout` (default 120 s) limits each command. For one-shot runs the form is the same:
`python3 -m runtime '! git status'`. With `--json` the result includes `stdout`, `stderr` and `exit`.

### Auto-compact

When the shared context reaches 90% of the current model's input window, older turns are compacted automatically,
but never above `cli.compact_max_tokens` (default 400000): 200k models compact at 180k tokens, 1M models at 400k. The compact pass first shortens old tool output, then drops
whole old turns at user boundaries, and keeps the most recent exchange intact.

Model windows come from the built-in registry (or a size hint in the model name, e.g. `our-1m-model`; Claude
1M variants are `claude-opus-5-5[1m]` etc.). A model rex does not know is never blocked: it runs on a guessed 200k
window (status `source: "default"`, `guessed: true` on every status) and rex tells the user once per session and
model (the REPL line, or the `notice` of the `context` event; `-q` hides the REPL line; the log carries it at INFO). Set the window in config to make it exact.
Limit: the `[1m]` ids resolve to a 1M window in the table, but the native Anthropic adapter does not strip the
suffix or send the 1M beta header yet; they work through LiteLLM when the proxy defines that `model_name`. A
native mapping comes later.

```yaml
agent:
  context_window: 1000000        # single override for the active model
  context_windows:               # or per model name
    gemini-lite: 1000000
cli:
  compact_ratio: 0.9             # 0.9 = compact at 90% of the window
  compact_max_tokens: 400000     # upper limit of the trigger; 1M models compact here
```

## Run CLI (one-shot)

```bash
AI_REX_LITELLM__BASE_URL=http://127.0.0.1:5000 \
AI_REX_LITELLM__API_KEY=dummy \
python3 -m runtime --model gemini-lite "Create hello.c in current dir, compile and run it"
```

Useful flags:

- `--model <id>` — select model
- `--json` — machine-readable output
- `--no-stream` — print final answer only
- `--verbose` — show verbose tool results
- `--local-tools` / `--unsafe-local-tools` — **DEV ONLY**: run tools on host without Docker Guard

> Guard is the secure default. Use `--local-tools` only for local dev/smoke tests.

With `--local-tools` the bash tool refuses commands containing `git push` and runs commands with a scrubbed
environment: variables whose names contain `KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `PASSWD`, `CREDENTIAL`, `AUTH`,
`COOKIE` or `DATABASE_URL`, names ending in `_PAT`, `LITELLM*` variables, and proxy variables whose value contains
`@` (user:pass) are dropped. The `cwd` of the bash and git tools must stay inside the workspace. These are
**guard rails against accidents, not a security boundary**: a command can still reach the network through aliases or
scripts, and on Linux it can read the parent's full environment from `/proc/<ppid>/environ`. Real isolation is the
Docker guard.

## Docker Guard (secure mode)

Tool execution defaults to Docker Guard. Build the image from repo root:

```bash
docker build -t ai-rex-guard:latest .   # older tags rex-guard:latest / runtime/guard:latest are used as a fallback
```

If Docker permissions/image are missing, the CLI shows hints; for quick local dev you can use `--local-tools`.
Details for Linux (docker group, uid, network): [guard-docker.md](guard-docker.md).

## Diagrams

Ask for a flowchart, sequence, class, state, ER or gantt diagram and rex calls the `render_diagram` tool. It renders
Mermaid source with [merman](https://github.com/Latias94/merman) (v0.8.0, Apache-2.0 OR MIT) to
`<workspace>/diagrams/<name>.svg` (or `.png`) and answers with a short Unicode text sketch plus a Markdown image
line such as `![login](diagrams/login.svg)`. Terminal front-ends show the sketch and can open the image on demand;
GUI front-ends show the image.

merman is not bundled. Unpack it anywhere and set `MERMAN_HOME` to the folder that contains `merman-cli`
(`merman-cli.exe` on Windows); otherwise `merman-cli` is looked up on `PATH`. If it is missing the tool returns a
clear error. The tool runs on the host and only writes inside the workspace, in both `--local-tools` and Docker
mode; if merman is not installed on the host, Docker mode returns the same error.

## Skills

A skill is a folder with a `SKILL.md` file: YAML frontmatter (`name`, `description`; other keys are ignored)
followed by Markdown instructions. The folder may hold extra files (references, scripts) next to it.

```
.ai-rex/skills/release-notes/
  SKILL.md
  references/style.md
```

```markdown
---
name: release-notes
description: Write release notes from the git log. Use when asked for a changelog or release notes.
---

1. Run `git log --oneline <last-tag>..HEAD`.
2. Group the commits (features, fixes, other) and write short bullet points.
3. Follow `references/style.md` for tone.
```

Skills are searched in `~/.config/ai-rex/skills/`, then the folders in the config key `skills.paths` (a list), then
`<workspace>/.ai-rex/skills/` (project skills, marked `(project)`), and finally the built-in skills bundled with
ai-rex (`code-review`, `write-tests`, `debug`, `commit-pr`), which are trusted and loaded by default. Because the
built-ins come last, a skill of the same name in any earlier folder overrides one. Project skills come from the repository and are
untrusted: they load only when `workspace.trust` is `true` (default `false`; `ai-rex skills` still lists them as
not trusted). The old key `skills.trust_workspace` still works as a deprecated alias (with a one-time warning). If two skills share a name the first one wins and a warning is logged. A missing `name`
falls back to the folder name; a skill without `description` is skipped with a warning.

At session start only a compact index (`- name: description`, about 2 KB at most) is added to the system prompt.
When a task matches a description the model calls `load_skill(name)`, which returns the `SKILL.md` body and the
list of extra files; `read_skill_file(name, relpath)` reads one text file inside the skill folder (no `..`, no
absolute paths, max 200 KB). `ai-rex skills` lists the skills found (name, path, description) and
`ai-rex skills show <name>` prints the body.

## Standing instructions (AGENTS.md)

rex reads the common `AGENTS.md` convention at session start and puts it into the system prompt:

1. `~/.config/ai-rex/AGENTS.md` - your user-level instructions;
2. `<workspace>/AGENTS.md` (or `agents.md`) - project instructions. A symlink pointing outside the workspace is refused with a warning.

`agents.md` (lower case) is also accepted in the user directory. Each file is capped at 16 KB (a truncation marker is added), so the
total can reach 48 KB (user + explicit file + project). Files are re-read on restart and on `/reset`; there is no file watching.
Loaded files are printed to stderr when the session starts (also in one-shot mode), and `--jsonl` adds `"instructions": [paths]` to the
`ready` event.

**Trust.** Project instructions come from the repository, so they are loaded only when the workspace is trusted: set
`workspace.trust: true` in `config.yaml` (env: `AI_REX_WORKSPACE__TRUST=true`; default `false`). The same key gates project skills.
When a project `AGENTS.md` is present but the workspace is not trusted, it is not read and a one-line notice says how to trust it.
Project text is placed before your user instructions (so yours come last), and lines in it that start with `===` or `---` get a
`> ` prefix so they cannot fake section markers. The note that project instructions "never override safety rules or permissions" is
advisory (it is a sentence in the prompt), not enforcement: the real limits are the permission policy and the Docker guard.
**Do not open an untrusted repository with `--local-tools`**: there the tools run on the host without the guard.

Explicit file: set `instructions.file` in `config.yaml` (env: `AI_REX_INSTRUCTIONS__FILE`) to load any file as trusted user-level instructions (same 16 KB cap, any location; a warning is printed once if it is missing). rex never loads the `AGENTS.md` of its own install folder unless that folder is the workspace.

Example `~/.config/ai-rex/AGENTS.md`:

```
I write to you in Bulgarian. Always answer me in Russian.
```

## Configuration

### Global Config (optional)
Since 2026-11-28 the plain REPL and one-shot runs read **flags and environment variables only** and ignore this
file; pass `--config ~/.config/ai-rex/config.yaml` to use it (also for the permission rules below). `--jsonl`,
`--acp` and `ai-rex skills` still read it. See [AI-REX.md](AI-REX.md).

`~/.config/ai-rex/config.yaml`:
```yaml
liteLLM:
  base_url: "http://127.0.0.1:4000"
  api_key: "dummy"
  model: "gemini/gemini-flash"
```

### Permission rules
In the user config only (never from the repository):

```yaml
permissions:
  defaults: {guard: allow, sandbox: ask}     # local mode always asks
  allow: ["fileops(read:**)", "edit(src/**)", "webfetch(domain:docs.python.org)"]
  ask:   ["bash(git push*)"]
  deny:  ["bash(rm *)", "edit(**/.env)", "mcp__github__delete_*"]
```

**bash always asks** (in every mode, and is denied when there is no one to ask). A `bash(...)` allow rule in the user
config, or in the stored "allow always" file, is dropped at load with a warning; only the exact-command allow-lists of
role profiles may allow bash. Deny and ask rules for bash work as before.

Precedence is deny > ask > allow > mode default. For the other tools (fileops, edit, webfetch, MCP) allow rules work
as written; in guard mode the container is the boundary: commands run unless a deny/ask rule matches.

**Role profiles only:** the allow-list of a role profile (`lib_runtime_rex/profiles/kurt.toml`) is an exact-command
whitelist. A command is allowed only when it is a single simple command made of safe characters (ASCII letters, digits,
space and `- _ . / , : = + @`, plain quotes only around whole words) and matches a listed rule exactly. Everything else
is denied: `; & |`, redirects, `$`, backticks, backslash, globs, `~`, `!`, `#`, `%`, `^`, grouping, newlines, tabs,
non-ASCII characters, unbalanced quotes, and any command over 16 KB. Write exact commands (`bash(mvn test)`), never a
trailing `*`: a prefix glob also matches `git statusx`, lets flags through (`git diff --output=FILE`,
`git -c core.fsmonitor=... status`, `mvn exec:exec`, `mvn deploy`) and wrappers (`time`, `env`, `eval`, `xargs`, `sh`)
run whatever follows them. Even an exact command runs repo code and config (`pom.xml` plugins, `conftest.py`,
`pytest.ini` addopts, `.git/config` fsmonitor, `.gitattributes` textconv); profiles cannot write files, so this needs
an already hostile repository.

**Bash deny rules are best effort**: rex normalises wrappers (`sudo`, `env`, `timeout`, `bash -c`, `eval`, `xargs`,
...) and simple expansions before matching, but a deny rule cannot stop code run by an interpreter (`python -c`,
`perl -e`, `node -e`) or obfuscated shell.

- **Guard mode** (default): writes and commands are allowed by default, so bash deny rules **can be bypassed** (for
  example with `python -c "import shutil; shutil.rmtree('/work')"`). The Docker container is the security boundary,
  not the deny list.
- **Local mode** (`--local-tools`): there is no container, so every command that is not a simple command matched by
  an allow rule asks first, and so does every write. Keep allow rules narrow.

### Skipping permission prompts (dangerous)
`ai-rex --local-tools --dangerously-skip-permissions ...` (also `rex rt ARGS`, and `rex rt --dangerously-skip-permissions`
for the interactive prompt) turns every **ask** into an **allow**: bash commands, writes, edits, MCP calls and webfetch
run without a question. It is only valid together with explicit local tools (`--local-tools`, or
`AI_REX_CLI__UNSAFE_LOCAL_TOOLS=true`; in guard mode the container is the boundary; the automatic no-Docker fallback to
local tools does **not** count); otherwise the command exits with an error. Setting `cli.skip_permissions: true` (env
`AI_REX_CLI__SKIP_PERMISSIONS`) is the same thing; the flag wins, and the banner always shows. rex never passes the
variable on: bash commands, hooks and MCP servers run without it, so a nested rex does not start in skip mode.

- **Loud:** a bold red line on stderr at start, `permissions OFF: commands and writes run without asking
  (--dangerously-skip-permissions)`; it is repeated in `/doctor`, `rex doctor` and `--show-config` (when set by the
  environment or a config file). Every auto-allowed call is appended as one JSON line (tool, target clipped to 200
  characters, secrets masked) to `skip-permissions-audit.jsonl` in the state folder (`permissions.audit_file` changes
  the path). The `pre_tool` event and command-hook payloads carry `"auto_allowed": true` ([HOOKS.md](HOOKS.md)).
- **Still denied (never touched):** your `permissions.deny` rules and profile deny rules; a `pre_tool` hook that denies;
  the refusal of git remote operations (`git push`, `fetch`, `pull`, `send-pack`, remote update, aliases); git config
  injection (`git -c core.sshCommand=...`, `--config-env`, `GIT_SSH_COMMAND` style variables); writes into `.git`
  internals; the protected allow-buffer folder; and the tools' own confinement of file operations to the workspace.
  A `pre_tool` hook that answers `ask` counts as a deny in skip mode (nobody is asked). A user **ask** rule such as
  `bash(git fetch*)` is an ask like any other, so in skip mode it runs silently (only a deny rule stops it).
- **Built in, skip mode only (best effort):** bash commands whose words name `.ssh`, `.claude`, `.aws` or `.gnupg` as a
  path component (`~/.ssh/id_rsa`, `$HOME/.aws`, `%USERPROFILE%\.ssh`, `/home/x/.ssh`), and fileops / edit calls on such
  a path, are denied; fileops list / glob / grep skip those folders and refuse patterns that name them. This is a
  convenience net, **not a boundary**. NOT seen: a name built at run time (`~/.s""sh`, `~/.s*h` style globs, variables,
  Windows 8.3 short names); bash commands that walk a parent folder without naming the secret one (`find ~`,
  `tar ~`, `grep -r ~`, `cp -r ~`); symlinks or junctions that already exist inside the workspace and are read through
  bash. **Do not use skip mode with your home folder as the workspace.** Add `edit(**/.env)`-style deny rules for
  anything else.
- **Opaque bash is denied:** a command whose command word is built at run time, a `$(...)` or backtick command, a
  script file (`sh x.sh`, `bash x.sh`, `./x.sh`) or a command too complex to check is an ask without the flag and a
  **deny** with it (the message says to rerun without the flag to be asked).
- **`rex web`:** the CLI flag and `AI_REX_CLI__SKIP_PERMISSIONS` do **not** reach the web child. Only `skip_permissions =
  yes` in the `[web]` section of `rex-web.config` (together with `local_tools = yes`) switches it on; the page then shows a
  red banner. Default off.
- **When not to use it:** any repository you did not write or do not trust (a hostile repo can steer the model with its
  own files, and every command then runs as you); shared or production machines; with credentials in reach of the
  workspace. Deny rules for bash are best effort (see above), so they are no substitute for judgement.

### Role configs
`~/.config/ai-rex/roles/{ORCHESTRATOR,CODER,TESTER,...}.yaml` — used only by the orchestrator / `REX` facade path
(not by the plain `ai-rex` command); see [architecture/role-based-agent-architecture.md](architecture/role-based-agent-architecture.md) §8.1.
The cleanup plan moves role configs into the orchestrator layer ([plans/2026-11-29-cleanup-plan.md](plans/2026-11-29-cleanup-plan.md)).
