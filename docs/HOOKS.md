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
| `cwd` | the workspace (null if unknown). The hook process itself starts there too, except in sandbox auto bash, where pre_tool hooks start in `/`: a guard that opens workspace files must use this field |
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
when ALL of the conditions below hold, a `pre_tool` hook answer `allow` for `bash` is final (no question). If any
fails, nothing changes: rex asks, and the start line says which path or rule failed.

**The trust rule (one rule, no case list).** Everything the decision depends on must be out of the agent's reach.
"Out of reach" means: owned by root (uid 0), not group- or other-writable, and the same for every parent folder up
to `/` (like OpenSSH StrictModes). Ownership, not `os.access`: the owner of a file can always `chmod` it, and a
folder you own can be renamed and replaced. So rex itself must not run as root (root could write them all).

1. **The flag**: `permissions.sandbox_auto_bash: true` (the boolean) in the YAML config file. `.env` and `AI_REX_*`
   variables are ignored for this key, and `hooks.pre_tool` / `hooks.on_error` must come from the same file too. A
   `Config` built without a YAML copy (the embedding API, `env_config()`) has no yaml-only keys at all.
2. **rex's own code and environment** (the code is what applies the verdict). rex's package folder and the vendored libraries it imported, its Python (`sys.executable`) and the user site-packages folder (when Python loads it) obey the trust rule: rex must be installed root-owned (a `.deb`, or a root-owned folder), not a checkout or portable install in your home. Auto mode is off when rex's own environment has any `LD_*` or `PYTHON*` variable or `BASH_ENV` / `ENV`: they already load code into rex.
   The **config files actually loaded** (the `config.yaml` in use, including an ACP `--config PATH`, and the `.env`
   if one is read) obey the trust rule. rex reads `/etc/ai-rex/config.yaml` (and `/etc/ai-rex/.env`) in preference
   to `~/.config/ai-rex/` when that file exists on Linux. That is the place to put it. Note: this precedence applies to every rex user on the machine and to all settings, not only to auto bash; and a key in `/etc/ai-rex/.env` must have mode 600 owned by root (or keep keys out of it), because rex reads it as root-owned data but any local user could read a 644 file.
3. **The guard hook argv has exactly one of two shapes**, with absolute paths, followed by `--long` or
   `--long=value` options only:
   - `["/opt/guard/guard", "--mode=strict"]`: one executable, which is not an interpreter;
   - `["/usr/bin/python3", "-I", "/opt/guard/check.py"]`: python with `-I` (isolated: no user site, no
     `PYTHONPATH`) and the script.

   Nothing else is accepted: no relative or bare names, no `-m`, `-c`, `-e` in any form (also attached like `-mguard`),
   no other interpreters (`node`, `perl`, `sh`, `env`, ...). The paths are resolved ONCE at start (symlinks
   followed) and rex runs exactly those resolved paths for the whole session, so a later PATH lookup or symlink
   change cannot swap the guard. The program and the script obey the trust rule. In auto mode pre_tool hook
   processes start with the working folder `/` (never the workspace or a temp folder); the payload `cwd` field still
   names the workspace, so a guard that opens workspace files must use that field, not its own cwd. They also run with a fixed minimal environment (`PATH=/usr/sbin:/usr/bin:/sbin:/bin`, `LANG=LC_ALL=C.UTF-8`, `HOME=/`, nothing else). A `--name=value` option whose value looks like a path must be an absolute path that obeys the trust rule too (a `~` or relative path value turns auto mode off).
4. **A matching hook**: some `pre_tool` hook matches `bash` (use `match: "*"`), it answered `allow`, and
   `hooks.on_error` is `deny` (a crashing guard must never count as "no opinion" next to another hook that allows).
5. **A sandbox, detected by rex itself** (`detect_sandbox()` in `ai_runtime_rex/core/agent/sandbox_auto.py`),
   reading the system only, never environment variables; always false on Windows and macOS hosts:
   - a Linux container: `/.dockerenv` or `/run/.containerenv` is a regular file owned by root; or
   - a locked-down WSL: the kernel release says `microsoft`/`wsl`, AND Windows interop is off
     (`/proc/sys/fs/binfmt_misc/WSLInterop` and `WSLInterop-late` missing, or their first line is `disabled`;
     `[interop] enabled=false` in `/etc/wsl.conf`), AND `sudo -n true` fails or sudo is not installed (a timeout
     counts as "sudo possible"). Windows drives may stay attached (`drvfs`/`9p`), but the start line then names
     their roots: `... Windows drives mounted at /mnt/c: guard must deny: /mnt/c`.
6. **A plain bash ask**: the call is rex's own default "bash always asks". An owner `ask` rule (for example
   `bash(git push*)`) and rex's "cannot be checked" asks (dynamic command word, too complex, substitution) keep
   asking even when the hook answers allow.

The answer is detected ONCE when the gate is built and pinned for the session; a marker file or a changed file
later changes nothing. A hook `deny` or a deny rule always wins. The decision source is `hook+sandbox` here (`hook`
otherwise). When the key is set, rex prints one line at start, for example `sandbox auto bash: on (WSL, interop off,
not root; no Windows drives mounted)` or `sandbox auto bash: off (/opt/guard/check.py: owned by uid 1000, not root)`.
"on" is printed only when everything above holds. Auto bash applies in every permission mode (guard, local,
sandbox).

```yaml
# /etc/ai-rex/config.yaml  (root-owned)
permissions:
  sandbox_auto_bash: true
hooks:
  on_error: deny
  pre_tool:
    - match: "*"
      command: ["/usr/bin/python3", "-I", "/opt/guard/check.py"]
```

Use `match: "*"`: the guard must see every tool (fileops, edit, grep, read, webfetch, mcp), not only bash.

### WSL setup recipe

Run as root once (`sudo -i`), then work as a normal user. In `/etc/wsl.conf` turn interop off:

```
[interop]
enabled=false
appendWindowsPath=false
```

then restart the distro (`wsl --shutdown` from Windows). Remove passwordless sudo for the working user
(`/etc/sudoers*`). Create the root-owned places and install the guard and the config:

```
install -d -m 755 -o root -g root /etc/ai-rex /opt/guard
install -m 644 -o root -g root check.py /opt/guard/check.py
install -m 644 -o root -g root config.yaml /etc/ai-rex/config.yaml
```

The guard's own data must be root-owned too: any policy file it reads and any module it imports outside the standard library (rex cannot see them; put them under `/opt/guard`, `install -o root`, mode 644, folders 755). Keep rex's state elsewhere (it defaults to `~/.config/ai-rex`, which is fine: it is only data). Start rex as the
normal user and read the start line: it must say `sandbox auto bash: on`. If it says `off (<path>: ...)`, fix that
exact path. If the Windows drives stay mounted, the line lists their roots: the guard must deny them (below).

### rex's own files

rex also protects its own files from tool writes in every mode, like `.git`: its config folder (`config.yaml`,
`.env`), the legacy `~/.config/runtime`, the state folder, and the guard program and script files named in a
`hooks.pre_tool` command (only files, never a bare folder). fileops and edit writes are refused exactly. For bash it
is only a HEURISTIC on the command text (a path that is named plus a write word or a redirect); it misses forms such
as `cd <config> && printf x > config.yaml`, `$HOME/...`, variables and `python -c "open(...)"`. Do not rely on it:
the real protection in auto mode is the trust rule above (root-owned config and guard). Reading stays allowed, but a
command that names such a path and also writes anywhere (for example `grep k config.yaml > /tmp/o`) is refused too;
the refusal text says so.

### Known limits

- A missing `WSLInterop` file is read as "interop off"; if binfmt_misc is not mounted, a registration would be
  invisible, and `/init <windows exe>` can start Windows programs without binfmt when the interop server runs (the
  guard must deny `/init`).
- rex's own install folder is not yet protected from tool writes in every mode (only the config and state folders are). In auto mode the trust rule covers it (item 2); outside auto mode install rex root-owned if you care.
- The protected-root list is computed on each rule check (a few `realpath` calls); it is not cached.
- Auto bash trusts the guard hook; the real boundary is the system (items 2, 3, 5), not the command text.
- Other `AI_REX_*` variables and files outside the trust rule can still change rex's other settings (rules,
  models); only the flag and the guard hooks are tied to the root-owned file.
- Environment variables of the rex process are the launcher's business: a `~/.profile` the agent edits could change
  them for the next session. The flag and the hooks are therefore read from the file only.

### What the guard hook must deny (defence in depth that rex cannot do alone)

A guard that reads command text cannot stop every trick; rex's own boundary is the trust rule and the system checks.
The guard should still deny, and treat as "cannot be checked" (ask or deny, never allow):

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

Tests: `tests/test_auto_trust.py`, `tests/test_sandbox_auto_bash.py`, `tests/test_own_paths.py`.
