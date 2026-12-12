# Command hooks: payload schema

Command hooks (`hooks.pre_tool`, `hooks.post_tool` in the config) are external commands (argument list, no shell)
that receive one JSON object on stdin and run with the workspace as their working directory. Implementation:
`ai_runtime_rex/core/hooks/commands.py` (payload), `ai_runtime_rex/core/agent/gate.py` (the gate calls it).

## Payload

```json
{
  "event": "pre_tool",
  "tool": "fileops",
  "args": {"operation": "read", "path": "a.txt"},
  "cwd": "C:/work/project",
  "session": null,
  "mode": "guard",
  "host": "rex",
  "agent_id": "reviewer-ab12cd34",
  "role": "REVIEWER",
  "session_id": "20261212-101500-ab12"
}
```

| Field | Meaning |
|---|---|
| `event` | `pre_tool` or `post_tool` |
| `tool` | tool name (`bash`, `fileops`, `edit`, ...) |
| `args` | the model's arguments; internal keys `_role` / `_agent_id` are removed |
| `cwd` | workspace the hook runs in (null if unknown) |
| `session` | older field, only set when the runner was built with a session name; kept unchanged |
| `mode` | `guard`, `local` or `sandbox` |
| `host` | constant `"rex"`: tells a shared guard which runtime is calling |
| `agent_id` | id of the sub-agent making the call; `null` for the top-level session |
| `role` | role name of that sub-agent (for example `REVIEWER`); `null` for the top-level session or when unknown |
| `session_id` | id of the session the call belongs to; for a call made outside an agent loop it is the runner's `session` value, or `null` when there is none |

`post_tool` payloads add `ok` (bool), `error` (string or null) and `result_preview` (at most 2000 characters).

Where the values come from: the agent loop (`LoopOptions.agent_id`, `role`, `depth`). A loop with `depth > 0`, or one that was
given an identity (`agent_id` other than the placeholder `default`, as `Rex.run_agent` does), is a
sub-agent and reports its id and role; the top-level loop (`depth == 0`) reports `null` for both, because its default
id and role are placeholders. `session_id` is the loop's session manager id. A call made outside an agent loop
(for example `rex rt`) sends `null` for `agent_id` and `role`.

`role` and `agent_id` are not authenticated: they are what the rex process reports. The model cannot set them
(the loop overwrites `_role` / `_agent_id` and strips them from `args`), but any other process speaking this hook
protocol can. A guard must treat `null` and any unknown role as the STRICTEST profile, and use the role only to
narrow what is allowed, never to widen it.

## Compatibility

The new fields (`host`, `agent_id`, `role`, `session_id`) are additions; every older field keeps its name and value,
so a hook written before them keeps working (tests: `tests/test_hook_caller_ctx.py`).

## Pre-tool answer

- exit 0, empty stdout: no opinion
- exit 0, stdout `{"decision": "allow|deny|ask", "reason": "..."}`
- exit 2: deny, stderr is the reason
- any other exit, timeout, spawn failure or bad output: `hooks.on_error` (`deny` by default, or `ignore`)

The strictest answer wins (deny, then ask, then allow). A hook can never allow `bash` without a question, except in
sandbox auto bash (below).

## Sandbox auto bash

Normally a hook `allow` never allows `bash` without a question: rex always asks for bash. One opt-in exception:
when ALL of these hold, a `pre_tool` hook answer `allow` for `bash` is final (no question):

1. `permissions.sandbox_auto_bash: true` is set in the YAML config file. `.env` and `AI_REX_*` variables are ignored
   for this one key (they can set other keys; they cannot switch this on). The value must be the boolean `true`.
2. rex itself detects a sandbox (`detect_sandbox()` in `ai_runtime_rex/core/agent/sandbox_auto.py`), reading the
   system only, never environment variables; always false on Windows and macOS hosts:
   - a Linux container: `/.dockerenv` or `/run/.containerenv` is a regular file owned by root; or
   - a locked-down WSL: the kernel release says `microsoft`/`wsl`, AND Windows interop is off
     (`/proc/sys/fs/binfmt_misc/WSLInterop` and `WSLInterop-late` missing, or their first line is `disabled`;
     `[interop] enabled=false` in `/etc/wsl.conf`), AND rex does not run as root, AND `sudo -n true` fails
     (no passwordless sudo). Windows drives may stay attached (`drvfs`/`9p`), but the start line then names
     their roots: `... Windows drives mounted at /mnt/c: guard must deny: /mnt/c`.
3. a `pre_tool` hook is configured, matches `bash`, answered `allow`, and `hooks.on_error` is `deny` (a crashing or
   missing guard must never count as "no opinion" next to another hook that allows).
4. every `pre_tool` hook is a program plus ABSOLUTE script paths outside the workspace, and neither the files nor
   their folders are writable by the user rex runs as. A relative argument (even one that does not exist yet, the
   agent could plant it), a plain word argument, and the inline or module forms `-m`, `-c`, `-e`, `--eval` (also
   combined, like `-Ic`) are refused: write options as `--mode=strict`, run the script as
   `["/usr/bin/python3", "-I", "/opt/guard/check.py"]`. In auto mode pre_tool hook processes also start with their
   working folder OUTSIDE the workspace (rex's config folder, else the temp folder), so nothing in the workspace is
   imported by accident; the payload `cwd` field still names the workspace. (Without auto bash, hooks keep the
   workspace as working folder.) Otherwise a guard the agent can rewrite or plant is no guard.
5. the call is a plain bash ask: rex's own default "bash always asks". An owner `ask` rule (for example
   `bash(git push*)`) and rex's "cannot be checked" asks (dynamic command word, too complex, substitution) keep
   asking even when the hook answers allow.
6. rex's config is out of the agent's reach: the config folder, `config.yaml` and `.env` are not writable by the
   user rex runs as, and the state folder (`AI_REX_STATE_DIR`, a portable install's `state`) lies OUTSIDE the config
   folder (by default it is the config folder, so set it elsewhere). Otherwise any tool, including a bash trick the
   text check misses, could rewrite `hooks.pre_tool` for the next session. In practice: keep the config in a
   root-owned folder or `chmod a-w` it, and run rex as a normal user.

The answer is detected ONCE when the gate is built and pinned for the session; a marker file created later changes
nothing. If any condition fails, nothing changes: rex asks. A hook `deny` or a deny rule always wins. The decision
source is `hook+sandbox` here (`hook` otherwise). When the key is set, rex prints one line at start, for example
`sandbox auto bash: on (container marker /.dockerenv)` or `sandbox auto bash: off (hooks.on_error is not deny ...)`.
"on" is printed only when a hook really matches bash.

```yaml
permissions:
  sandbox_auto_bash: true
hooks:
  on_error: deny
  pre_tool:
    - match: "*"
      command: ["/usr/bin/python3", "-I", "/opt/guard/check.py"]
```

Use `match: "*"`: the guard must see every tool (fileops, edit, grep, read, webfetch, mcp), not only bash.

rex also protects its own files from tool writes in every mode, like `.git`: its config folder (`config.yaml`,
`.env`), the legacy `~/.config/runtime`, the state folder, and the guard program and script files named in a
`hooks.pre_tool` command (only files, never a bare folder). fileops and edit writes are refused exactly. For bash it
is only a HEURISTIC on the command text (a path that is named plus a write word or a redirect); it misses forms such
as `cd <config> && printf x > config.yaml`, `$HOME/...`, variables and `python -c "open(...)"`. Do not rely on it:
the real protection in auto mode is item 6 (non-writable config) and item 4 (non-writable guard). Reading stays
allowed, but a command that names such a path and also writes anywhere (for example `grep k config.yaml > /tmp/o`)
is refused too; the refusal text says so.

`sandbox_auto_bash` applies in every permission mode (guard, local, sandbox): the key plus the system checks decide,
not the mode.

### Known limits

- A missing `WSLInterop` file is read as "interop off"; if binfmt_misc is not mounted, a registration would be
  invisible, and `/init <windows exe>` can start Windows programs without binfmt when the interop server runs (the
  guard must deny `/init`).
- The protected-root list is computed on each rule check (a few `realpath` calls); it is not cached.
- Auto bash trusts the guard hook; the real boundary is the system (items 2, 4, 6), not the command text.

### What the guard hook must deny (defence in depth that rex cannot do alone)

A guard that reads command text cannot stop every trick; rex's own boundary is items 2 and 4 above. The guard
should still deny, and treat as "cannot be checked" (ask or deny, never allow):

- any path under a Windows drive root (`/mnt/<letter>`, any case; the roots named in the start line; `/mnt/wsl`,
  `/mnt/wslg`, `/mnt/host`, `/run/desktop/mnt/host`), also reached by `..`, `~`, quoting, `$VAR`, `$(...)`, or after
  `cd` / `pushd` into them (rex does not stop `cd /mnt/c && rm -rf Users` by itself: that is the guard's job);
- symlinks and filesystem changes (`ln`, `chroot`, `nsenter`, `unshare`, attaching drives); for file tools,
  resolve the real path first;
- Windows programs: `*.exe`, `*.cmd`, `*.ps1`, `cmd.exe`, `powershell.exe`, `wsl.exe`, `explorer.exe`, `wslpath`,
  `/init`, and any file starting with `MZ`; writes to `/proc/sys/fs/binfmt_misc`;
- `sudo`, `su`, `doas`, `pkexec`, and writes to `/etc/wsl.conf`, `/etc/fstab`, `/etc/sudoers*`;
- interpreters with inline code (`python -c`, `perl -e`, `node -e`, `bash -c`, `eval`, `xargs`, `find -exec`,
  `base64 -d | sh`);
- rex's own files (above), the guard script and its folder.

The guard must also treat `role: null` and unknown roles as the strictest profile (see the payload section).

Tests: `tests/test_sandbox_auto_bash.py`, `tests/test_own_paths.py`.
