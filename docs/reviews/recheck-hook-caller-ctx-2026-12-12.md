# Re-check: hook caller context + sandbox auto bash (2026-12-12)

Scope: the fixes after review `008ba89` (`d8cb396`, `25553ab`, `c7ea764`, `ee488b3`, `4a8d000`, `5374b21`,
`caa41aa`) and a pre-push scan of the whole branch diff `9d20585..HEAD`. Reviewer: claude-opus-5-5 (independent).
I re-ran the probe scripts from the first review, updated for the new API, against `caa41aa`. On Windows the
Linux/WSL probes fake the system through the injectable parameters of `detect_sandbox()` / `guard_hooks_protected()`.

## Verdict: FIX FIRST

Most findings are closed, and closed well: pinned detection, the root-owned marker check, the WSL lockdown,
`on_error: deny`, "plain bash ask only", and the docs. Two holes remain in the "the agent cannot switch it on or
replace the guard" claim. One of them was introduced by the new guard-path check. Both are small fixes (F1, F2).
F3 and F4 are one-liners and should go in the same round.

## Tests

- `pytest -q tests/test_hook_caller_ctx.py tests/test_sandbox_auto_bash.py tests/test_own_paths.py tests/test_gate.py
  tests/test_layering.py tests/test_app_budget.py`: **110 passed, 19 subtests passed, 1 warning** (runtimelib
  deprecation).
- Wider run (`test_ai_header`, `test_config`, `test_rex_config`, `test_permission_dynamic_command`,
  `test_permission_rules`, `test_permission_rules_characterisation`, `test_rexlib_rules`,
  `test_rexlib_rules_scanner`): **378 passed, 2 failed, 259 subtests passed**. Both failures are the installer tests
  in `test_rex_config.py`, and both fail on "py_vision_free: no local copy found" (no wheel cache in this
  worktree). They are not related to this change.
- `test_mypy_typed_modules.py`: 2 skipped.

## Status of the first review's findings

| # | Status | Where | Evidence / remark |
|---|---|---|---|
| H1 explicit ask / unsafe overridden | CLOSED | `gate.py:271` `_plain_bash_ask`, used at `gate.py:310` | Probe, guard/sandbox/local modes: `git push origin x` (ask rule), `$(echo rm) -rf ...` and `eval "$X"` all ask; `make` auto-allowed. Tests `test_explicit_ask_rule_keeps_asking`, `test_dynamic_command_word_keeps_asking`, `test_git_push_ask_rule_keeps_asking`. |
| H2.1 config self-edit | PARTLY | `own_paths.py:85` `_bash_writes_own` | fileops/edit writes to `config.yaml` are DENY. Bash: `echo x > ~/.config/ai-rex/config.yaml` and `cp evil.yaml ~/.config/ai-rex/` are DENY. These bypass it and get ALLOW (default): `cd ~/.config/ai-rex && printf x > config.yaml`, `printf x > $HOME/.config/ai-rex/config.yaml`, `D=~/.config; printf x > $D/ai-rex/config.yaml`, `python -c "open('<config>/config.yaml','w')"`. See F2. |
| H2.2 guard script writable | PARTLY (new hole) | `sandbox_auto.py:131-150` `_hook_paths` | Absolute, workspace and writable checks work. But the check passes (`True`) for `["/usr/bin/python3", "check.py"]` when `check.py` does not exist yet, and for `[..., "-m", "guard"]` and `[..., "-c", "import guard"]`. Hooks run with `cwd = workspace` (`commands.py` `_execute`), so the agent writes `check.py` / `guard.py` into the workspace and its own code becomes the guard. See F1. |
| H2.3 env sets the flag | PARTLY | `config.py:53,61,126` closed; `runtime/envconfig.py:261` open | `Config.load` with `AI_REX_PERMISSIONS__SANDBOX_AUTO_BASH=true` gives `get(..., yaml=True)` = None. But `env_config()` (the embedding API `ai_runtime_rex.api.Agent`) builds `Config(data)` from the environment with no YAML snapshot, so `yaml=True` falls back to the env data: probe printed `True`. See F3. |
| H2.4 docs `match: "bash"` | CLOSED | `docs/HOOKS.md` example | `match: "*"` and `on_error: deny` are in the example. |
| H3 WSL boundary | CLOSED within the owner's model (drives may stay mounted; the guard denies them) | `sandbox_auto.py:67-82`, `:85-120` | Probes: interop `enabled` gives off; empty interop file gives off (fail-closed); passwordless sudo gives off; interop `disabled` + 9p `/mnt/c` gives on, and the status line names `guard must deny: /mnt/c`. Residual: F4, F5. |
| M1 on_error ignore | CLOSED | `gate.py:239` `_pin_auto_bash` | Probe: status `off (hooks.on_error is not deny ...)`, bash asks. Test `test_on_error_ignore_turns_it_off`. |
| M2 marker after start | CLOSED | `gate.py:194-197` pinned; `sandbox_auto.py` `_container_marker` (`lstat`, regular file, uid 0) | Probe: gate built with no sandbox, detection flipped to True later, bash still asks. Tests `test_later_marker_does_not_flip_the_mode`, `test_marker_not_root_owned_or_symlink_or_dir_is_ignored`. |
| M3 status on with non-matching hook | CLOSED | `gate.py:239` | Probe: `off (no pre_tool hook matches bash (use match: "*"))`. |
| M4 missing tests | CLOSED for the first review's list | `tests/test_sandbox_auto_bash.py`, `tests/test_own_paths.py`, `tests/test_hook_caller_ctx.py:111` | New tests are needed for F1-F4. |
| L1 mode pin status | PARTLY | `gate.py:262` vs `sandbox_auto_bash_status` | Behaviour is fail-closed (tested). The status property still reads the pinned `_auto_bash`, so after a mode pin it can still say "on". Use `_sandbox_auto_bash()` in the property. |
| L2 auto bash in every mode | OPEN (owner choice) | `docs/HOOKS.md` | Not documented. One sentence is enough. |
| L3 Rex.run_agent identity | CLOSED | `extras/rex.py:162`, `tool_calls.py:78` | Test `test_agent_with_identity_at_depth_zero_is_reported`. |
| L4 signature sniffing edge | OPEN (accepted, LOW) | `tool_calls.py:79-89` | Unchanged; fails closed. |
| L5 null role = strictest | CLOSED | `docs/HOOKS.md` payload section | |
| L6 docs contradiction | CLOSED | `docs/HOOKS.md` | |
| L7 session_id wording | CLOSED | `docs/HOOKS.md` table | |

## Fixes required before push

### F1 (HIGH, introduced by the H2.2 fix): the guard can be planted through a relative or module argument
`sandbox_auto.py:148`: a relative argument counts as a path only if it already exists in the workspace or
contains a slash, and `-m` / `-c` forms are not examined. **Fix:** in `guard_hooks_protected`:
- refuse any non-flag argument that is not absolute, whether it exists or not;
- refuse interpreter forms `-m`, `-c`, `-e` (python, perl, node, sh/bash);
- additionally run pre_tool hooks with a cwd outside the workspace (for example the folder of the absolute
  script, or `/`). The payload `cwd` field keeps the workspace. This also defeats `python` putting `''` on
  `sys.path` for `-c`/`-m`.
- Recommend `python -I` in the docs example.
- Add tests: `["/usr/bin/python3", "check.py"]` with no `check.py`, `-m guard`, `-c "import guard"`, all expected
  to be refused.

### F2 (HIGH): in auto mode, bash can still rewrite rex's config for the next session
The bash heuristic is text matching and will always have bypasses (four shown above). With auto bash on, the guard
hook is the only other check, and it is also text matching. One rewrite of `hooks.pre_tool` to an
always-allow program (for example `/bin/echo '{"decision":"allow"}'`, absolute and not writable, so it passes
item 4) removes the guard from the next session on. **Fix:** treat it like the guard script, at OS level. In
`_pin_auto_bash` require that `config.yaml`, `.env` and the config folder are not writable by the rex user. Also
require the state folder to be outside the config folder (`state_home()` defaults to `~/.config/ai-rex` for a git
checkout or .deb; a writable folder lets the agent replace a read-only file). The status line should say e.g.
`off (config file ~/.config/ai-rex/config.yaml is writable by the agent)`. Document it as HOOKS.md item 6. Keep the
bash heuristic as a convenience for the non-auto case, where bash asks anyway.

### F3 (MEDIUM): the embedding API still lets env vars switch the flag on
`runtime/envconfig.py:261`: `return Config(data)` -> `return Config(data, {})` (there is no YAML file in this
path, so the YAML-only key is never set). Add a test with `AI_REX_PERMISSIONS__SANDBOX_AUTO_BASH=true` through
`env_config()`. `docs/HOOKS.md` item 1 is currently not true for `ai_runtime_rex.api.Agent`.

### F4 (MEDIUM): `sudo -n` timeout fails open
`sandbox_auto.py:37-44`: `TimeoutExpired` returns False, which means "no passwordless sudo" and keeps WSL a
sandbox. Unknown must mean unsafe: return True on `TimeoutExpired` and keep False only for "sudo not installed"
(`FileNotFoundError`). Call `/usr/bin/sudo` by absolute path, not through PATH. Optional: also treat membership
in `docker`, `lxd` or `incus` groups (`os.getgroups()` + `grp`) as root-equivalent. Note the 3 s timeout can run
once per gate, i.e. per sub-agent; consider caching the result per process.

## Should fix (LOW / MEDIUM, not blocking)

- **F5** (MEDIUM, not verified on a real WSL): an absent `/proc/sys/fs/binfmt_misc/WSLInterop` is read as
  "interop off". If binfmt_misc is not mounted, an existing registration is invisible. Require
  `/proc/sys/fs/binfmt_misc/status` to exist before trusting absence. Also check that no `/run/WSL/*_interop`
  socket exists, because `/init <windows exe>` can launch Windows programs without binfmt when the interop server
  runs. The guard list already denies `/init`.
- **F6** (LOW): `gate.py:194` adds every hook argument that contains a slash to the protected roots. An argument
  `/` or `/tmp` would deny writes under it everywhere. This fails closed but is surprising. Add only the paths
  `_hook_paths` resolves to files.
- **F7** (LOW): own_paths false positives on reads. `grep model ~/.config/ai-rex/config.yaml > /tmp/out` and
  `cp ~/.config/ai-rex/config.yaml backup/` are DENY. That is acceptable, but say it in the deny message.
- **F8** (LOW): `own_roots()` runs `realpath` on several paths on every `evaluate()`. Cache the roots per gate
  when the environment does not change.
- L1, L2 above.

## Pre-push scan of `9d20585..HEAD`

- Secrets / tokens (`sk-`, `ghp_`, `AKIA`, private key blocks, literal key/token/password values): none found.
- Personal paths in added lines (`C:/Users/<name>`, the work account name): none found.
- Company traces (`A1`, company mail domains, company names): none found.
- Licence headers: all 12 changed or new `.py` files carry `SPDX-License-Identifier: MIT`, the personal copyright
  line and an `AI models:` line. Three older files changed `# LLM:` to `# AI models:`, which is consistent.
- Commits: all 13 by `Peter Kokosharov <peter.kokosharov@gmail.com>`, every one with an `AI-Models:` trailer.
  All except the review commit `008ba89` also carry `Co-Authored-By: Claude`. That is allowed in the personal
  repos; mentioned only so the owner knows.
- Probe output during this re-check printed local Windows paths (the Python install and the config folder). They
  stayed in the console. This file names no local path.

Verdict for the push: **FIX FIRST** (F1, F2; F3, F4 in the same round). After that, a short re-check of F1-F4 is
enough.

Sources: branch `feat/hook-caller-ctx` at `caa41aa` (read 2026-12-12); probe runs and test runs 2026-12-12.
