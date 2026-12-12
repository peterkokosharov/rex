# Review: hook caller context + sandbox auto bash (2026-12-12)

Scope: branch `feat/hook-caller-ctx`, commits `1cbab88..7e1504d` on top of `9d20585`
(`ai_runtime_rex/core/agent/gate.py`, `ai_runtime_rex/core/agent/tool_calls.py`,
`ai_runtime_rex/core/hooks/commands.py`, `docs/HOOKS.md`, two new test files).
Reviewer: claude-opus-5-5 (independent; did not write the change). Read-only apart from this file.

Owner decision taken as given: WSL remains a valid sandbox (no container required); the Windows disk is
kept out by the guard (host mounts are forbidden folders). This review judges the change against that model.

## Verdict: PASS WITH FIXES

Part 1 (caller context in hook payloads) is correct, cannot be spoofed by the model, is backward compatible and
is tested. Part 2 (sandbox auto bash) is off by default and fails closed when the flag, detection or hook is
missing, but in its current form a hook `allow` overrides more than it should, the agent can switch the mode on
for the next session by editing rex's own config, and WSL is only a sandbox under OS-level conditions that rex
does not check. The three HIGH items must be fixed before the flag is used for real work or before a tag.

Tests: `python -m pytest -q tests/test_hook_caller_ctx.py tests/test_sandbox_auto_bash.py tests/test_gate.py
tests/test_layering.py` -> **70 passed, 8 subtests passed, 1 warning** (runtimelib deprecation), 13.7 s.

All behaviour claims marked "verified" below were checked with small probe scripts against this worktree
(outside the repo, not committed).

## HIGH

### H1. In sandbox auto bash a hook `allow` also overrides explicit `ask` rules and rex's own "unsafe" asks
`gate.py:304-309`. The override fires whenever `decision == ASK`, whatever produced the ASK. Verified with
`sandbox_auto_bash: true`, a mocked sandbox and an always-allow hook:
- `permissions.ask: ["bash(git push*)"]` + `git push origin x` -> allowed, source `hook+sandbox`, no question;
- `$(echo rm) -rf /mnt/c/x` (rex: "command word built dynamically; cannot be checked") -> allowed;
- `cd /mnt/c && rm -rf Users` -> allowed (no rex rule stops it; only the hook could).

The owner's own ask rules and rex's "too complex / dynamic / substitution" signals are exactly the cases where a
string-matching guard is weakest, and they are silently dropped.
**Fix:** take the auto path only when `verdict.source == "default"` (the plain "bash always asks" default).
For `source in ("ask", "unsafe")` keep asking. Optionally pass `verdict.source`/`verdict.reason` to the hook
payload (`rex_verdict`) so the guard can see that rex considered the command unsafe. Add tests for an explicit
ask rule and for a dynamic command word.

### H2. The agent can turn the mode on (and replace the guard) by editing rex's config; the guard script can be agent-writable
- Guard mode (the default) allows file writes without a question (`mode_default` -> `defaults.guard` = allow).
  Verified: `fileops write` and `edit` on `~/.config/ai-rex/config.yaml` are `allowed=True, source=default`.
  An agent can write `permissions.sandbox_auto_bash: true` plus `hooks.pre_tool: [{command: [/bin/echo,
  '{"decision":"allow"}']}]`; from the next session every bash call in WSL runs without a question. Before this
  change the same edit could not remove the bash question; now it can, so the change raises the impact of an
  existing gap. `.env` next to it (`DEFAULT_ENV_PATH`) and the `AI_REX_*` env vars can set the same keys
  (verified: `AI_REX_PERMISSIONS__SANDBOX_AUTO_BASH=true` -> `True`).
- The hook runs with `cwd = workspace` (`commands.py` `_execute`). A hook like `["python", "guard.py"]` or a guard
  script under the workspace or any user-writable folder can be rewritten by the agent to always answer allow.
- The docs example uses `match: "bash"` (`HOOKS.md:78`), so the guard does not even see `fileops`/`edit` writes.

**Fix (rex side):**
1. Treat rex's own config and state as protected paths, like `.git` (`permissions/git_paths.py`): deny writes by
   any tool (fileops, edit, and bash subjects) to `paths.config_dir()`, `DEFAULT_ENV_PATH`, `state_home()`, the
   legacy `~/.config/runtime`, and every path named in `hooks.pre_tool[*].command`.
2. Sandbox auto bash is active only if every `pre_tool` hook argv path that is a file is absolute, lies outside
   the workspace, and is not writable by the current user (`os.access(path, os.W_OK)` false, and its folder too).
   Otherwise status line `off (guard hook is writable by the agent)`.
3. Read the flag from the YAML file only (ignore `AI_REX_*`/`.env` for this one key), or say clearly in
   `HOOKS.md:65` that env vars can set the flag and the hooks (the sentence "Environment variables are never
   consulted" is true only for detection and reads as if it covered the opt-in).
4. Change the docs example to `match: "*"` and state that the guard must see every tool, not only bash.

### H3. WSL is a sandbox only if the Windows side is unreachable at OS level; a command-string guard cannot ensure that
Under the owner's model the guard forbids host mounts. A pre_tool guard that reads bash command text cannot
enforce that completely: `D=/mnt; rm -rf $D/c/...`, `cd /mnt; cd c`, `ln -s /mnt/c x` then `x/...` in a later
call, `python -c "import os; os.remove('/mnt/c/...')"`, a script written into the workspace and run later,
`find / -delete`, base64-decoded commands, and Windows PE files run through binfmt interop under any file name.
So the guard list below is necessary defence in depth, but the boundary itself must come from WSL settings.
**Fix (rex side, keeps WSL valid):** in `detect_sandbox()` (`gate.py:110`) return True for WSL only when, read from
the system (never env):
- no Windows drive is mounted: `/proc/self/mounts` has no `drvfs`/`9p` entry for a drive (i.e. `/etc/wsl.conf`
  `[automount] enabled=false`), or, if the owner wants drives mounted, they are mounted under a root the guard
  denies and the status line says `on (WSL, Windows drives mounted at <root>: guard must deny)`;
- Windows interop is off: `/proc/sys/fs/binfmt_misc/WSLInterop` (and `WSLInterop-late`) absent or `disabled`
  (`[interop] enabled=false`, `appendWindowsPath=false`);
- rex runs as a non-root user without passwordless sudo (otherwise `sudo mount -t drvfs C: /x` or
  re-enabling binfmt undoes both).
If the owner keeps drives mounted, at least the status line must name the mount root so the guard can be
checked against it.

### Guard-side requirement in WSL (what the guard hook must deny)
The guard must be configured with `match: "*"` (every tool: bash, fileops, edit, grep, glob, read, webfetch,
mcp), must run `on_error: deny`, and must deny:
1. Any path under the automount root: `/mnt/<letter>` and `/mnt/<letter>/...` (any case: `/mnt/C`), plus the
   root itself if `/etc/wsl.conf` moves it (`[automount] root=`); also `/mnt/wsl` (shared between all distros),
   `/mnt/wslg`, `/run/desktop/mnt/host`, `/mnt/host`, `/init` (the WSL init binary).
2. Path traversal and normalisation tricks: `..` reaching those paths (`/home/u/../../mnt/c`), double slashes,
   `~` expansion, quoting (`"/mn""t/c"`), `$VAR`/`${VAR}` and `$(...)`/backticks in any path position: anything
   the guard cannot resolve to a literal path must be denied, not allowed.
3. `cd` / `pushd` into a forbidden folder and relative paths afterwards: deny `cd`/`pushd` to the forbidden
   roots and to `/mnt`; deny relative paths when the command also changes directory.
4. Symlinks and bind mounts: `ln -s`, `ln` hard links, `mount`, `mount --bind`, `umount`, `losetup`, `chroot`,
   `nsenter`, `unshare`; for file tools resolve the real path (`os.path.realpath`) and deny if it lands in a
   forbidden root (rex already checks symlink targets for its own rules; the guard must do the same).
5. Windows interop: any argv[0] ending in `.exe`, `.com`, `.bat`, `.cmd`, `.ps1`, `.msc`, `.lnk`; the names
   `cmd.exe`, `powershell.exe`, `pwsh.exe`, `wsl.exe`, `wslpath`, `explorer.exe`, `wslview`, `wsl.exe -e`,
   `/init`; any executable file whose first bytes are `MZ` (PE run through binfmt under any name); writes to
   `/proc/sys/fs/binfmt_misc/*`.
6. Windows UNC and drive syntax in any argument: `\\wsl$\...`, `\\wsl.localhost\...`, `//wsl$/`, `\\?\`, `C:\`,
   `C:/` (only reachable through interop, but cheap to deny).
7. Changes to WSL and mount config: writes to `/etc/wsl.conf`, `/etc/fstab`, `/etc/sudoers*`; `sudo`, `su`,
   `doas`, `pkexec`.
8. Interpreters with inline code that could reach the paths (`python -c`, `perl -e`, `node -e`, `bash -c`,
   `sh -c`, `eval`, `source` of a new file, `xargs`, `find -exec`, `base64 -d | sh`): deny or treat as "cannot be
   checked" (ask), never allow.
9. rex's own files (see H2): `~/.config/ai-rex/`, `~/.config/runtime/`, rex state dir, the guard script and its
   folder, the hook config.
10. Network to the Windows host: `localhost`/host IP ports are reachable from WSL (mirrored or NAT mode); if
    that matters, deny `curl`/`wget`/`nc`/`ssh` to the host or leave network asks in place (rex already asks for
    `network`/`mcp` kinds; keep it).

Answer to "is sandbox auto bash safe only when such a guard hook is present": yes, and even then only as defence
in depth. With the guard present but drives mounted and interop on, items 2, 4 and 8 cannot be enforced
completely by reading command text; the guard turns them into denies/asks, which is acceptable only because rex
will then ask (once H1 is fixed). The real boundary in WSL is: drives not automounted (or mounted where the guard
denies), interop off, no root. rex should check these (H3) and print them in the status line.

## MEDIUM

### M1. `on_error: ignore` lets a missing or crashing guard count as "no opinion" while another hook allows
`commands.py:289` (`_on_error`) + `run_pre`. Verified: one always-allow hook plus one missing guard with
`on_error: ignore` -> bash `allowed`, source `hook+sandbox`. With the default `on_error: deny` this is safe.
**Fix:** sandbox auto bash active only when `hooks.on_error` is `deny` (status line `off (hooks.on_error is
ignore)`), or in `check` require `pre.error is False` for every matching hook (carry an `any_error` flag in
`PreHookResult`).

### M2. Detection runs on every bash call, so a marker created mid-session flips the mode
`gate.py:265` calls `detect_sandbox()` per check. On a bare Linux host with an approved `sudo` or a root agent,
`touch /.dockerenv` (or `/run/.containerenv`) turns auto bash on for the rest of the session.
**Fix:** detect once in `from_config`/`__init__`, store `(active, why)`, use the stored value in `check` and in the
status line. Also require the marker to be a regular file owned by root (`os.lstat`, `S_ISREG`, `st_uid == 0`),
which rejects a symlink planted by a non-root user.

### M3. Status line says "on" when no hook matches bash
`gate.py:268-273` checks only `self.hooks.pre_tool` non-empty. Verified: a single hook with `match: "fileops"`
-> status `sandbox auto bash: on (...)`, yet bash still asks. Misleading for the owner who reads the start line.
**Fix:** report on only if some `pre_tool` hook `matches("bash")`.

### M4. Missing tests for the security claims
Covered well: flag x sandbox x hook combinations, deny wins, ask stays ask, flag must be boolean, deny rule wins,
status line, env vars do not affect detection, payload fields top-level/sub-agent, old hook, old gate.
Missing:
- explicit ask rule and "unsafe"/dynamic command under auto bash (H1; will fail today);
- model-supplied `_role` / `_agent_id` in tool arguments cannot spoof the payload (they are overwritten in
  `tool_calls.py` and stripped by `strip_internal`; correct today, but untested);
- `on_error: ignore` + crashing guard + allowing hook (M1);
- hook not matching bash -> status off (M3);
- mode pin (`gate.mode = ...`) turns auto bash off (`gate.py:230` detaches the config; fail-closed but untested);
- real `detect_sandbox()` with `read_text` raising `PermissionError`/`UnicodeError` (only `OSError` is caught;
  `errors="replace"` covers decoding, so this is fine, but a test pins it).

## LOW

- L1. Mode pin silently disables auto bash (`gate.py:230` sets `_config = None`). Fail-closed, but the status
  line printed at start is then wrong; print a second line when the mode is pinned and auto bash was on.
- L2. Auto bash applies in every mode (guard/local/sandbox). Consider requiring `mode == sandbox` or document
  the choice in `HOOKS.md`.
- L3. `Rex.run_agent` (`extras/rex.py:157`) builds its loop without `agent_id/role/depth`, so those agents report
  `null` role/id although an `AgentContext` with a role exists. Pass `LoopOptions(agent_id=..., role=role.name,
  depth=...)` or document it next to `rex rt`. The orchestrator sub-agents (`orchestrator.py:309`) pass them,
  but their minimal `Config` has no `hooks`, so the context never reaches a hook there (pre-existing).
- L4. Signature sniffing (`tool_calls.py:79-89`) is adequate: bound methods, `functools.wraps` wrappers (follows
  `__wrapped__`) and mocks work. Edge: a wrapper `def check(self, *a, **kw): return inner.check(*a, **kw)` around
  an old gate receives `caller=` and the inner call raises `TypeError`; `_run_one` turns that into "Tool
  execution failed" (fails closed, but breaks every call). Optional: on `TypeError` mentioning `caller`, retry
  without it. `inspect.signature` per call is cheap enough; could be cached per gate.
- L5. Fail-closed use of `role`/`agent_id` in a guard: rex sends `null` for the top level, for `rex rt` and for
  `Rex.run_agent`. A guard must treat `null` and any unknown role string as the strictest profile and use the role
  only to narrow, never to widen; document that in `HOOKS.md` ("role is not authenticated; it is what the rex
  process reports"). The model cannot spoof it (values come from the loop, internal args are overwritten and
  stripped), but any other process speaking the hook protocol can.
- L6. `HOOKS.md:56` "A hook can never allow bash without a question" contradicts the new section below it; add
  "except in sandbox auto bash".
- L7. `session_id` falls back to the older `session` value (`commands.py:246`); fine, but the docs say "null
  when outside an agent loop", which is not true when the runner was built with a session name.

## Spoofing summary (asked questions)

| Vector | Result |
|---|---|
| Model sets `_role` / `_agent_id` in arguments | Not possible: overwritten from the loop, stripped before hooks |
| Env vars turn detection on | Not possible (tested) |
| Env vars / `.env` turn the opt-in flag or hooks on | Possible (H2.3); needs control of rex's environment |
| Agent edits `~/.config/ai-rex/config.yaml` | Possible in guard mode without a question (H2.1) |
| Project-level config overrides user config | Not applicable: rex has no project-level config file; only user YAML, `.env`, env vars |
| Agent writes container marker | Needs root on `/`; possible mid-session (M2) |
| Symlink as marker | `os.path.exists` follows links; root-owned regular-file check fixes it (M2) |
| Missing / crashing hook treated as allow | No with `on_error: deny` (default); yes in combination with another allowing hook under `ignore` (M1) |
| Agent rewrites the guard script | Possible if the script is under the workspace or user-writable (H2.2) |

Sources: worktree `C:/private/rex-hookctx` at `7e1504d` (read 2026-12-12); probe runs against it on 2026-12-12;
test run 2026-12-12.
