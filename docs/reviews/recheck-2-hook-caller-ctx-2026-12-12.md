# Second re-check: hook caller context + sandbox auto bash (2026-12-12)

Scope: the fixes after re-check `7737c35`: `ee2f22d` (F3), `bf666f2` (F1, F2, F4, F6, L1), `3833caf` (docs, F7).
Reviewer: claude-opus-5-5 (independent). I re-ran the probes from the first re-check against `3833caf`. Linux
behaviour is simulated through the injectable parameters (and `posixpath.isabs`), because the probes run on a
Windows host.

## Verdict: FIX FIRST

The fixes for the named cases work: relative script, `-m`/`-c`/`-Ic`, writable config, state inside config,
env through `env_config`, sudo timeout, and `/` as an argument. Four planting paths remain, and two of them
come from the new checks themselves:
- the attached-flag forms `-mguard` and `-cimport guard`;
- a PATH re-lookup on every hook run;
- `os.access` used as the "not writable" test, which a user-owned file defeats by `chmod`;
- Python's user site-packages loaded by the guard interpreter.

All four have short fixes (G1-G4). G5-G7 are smaller.

## Tests

`pytest -q tests/test_hook_caller_ctx.py tests/test_sandbox_auto_bash.py tests/test_own_paths.py tests/test_gate.py
tests/test_layering.py tests/test_app_budget.py tests/test_ai_header.py tests/test_config.py
tests/test_permission_rules.py tests/test_permission_dynamic_command.py`: **295 passed, 278 subtests passed,
1 warning** (runtimelib deprecation). I did not run the installer tests (no wheel cache).

## Probe results for the re-check fixes

| Fix | Status | Probe result |
|---|---|---|
| F1 relative / module / inline | PARTLY | Refused: `check.py`, `guard`, `-m guard`, `-c x`, `-Ic x`. **Accepted:** `-mguard`, `-Imguard`, `-cimport guard` (Python takes the attached forms) and `node --eval=...`. Hook cwd: `pre_cwd` = config folder when auto bash is on (`gate.py` `_hook_cwd`), so `-mguard` imports from there. That is safe only while that folder is really protected (see G3). If the config folder is missing, the cwd falls back to the temp folder, which anyone can write. See G1. |
| F2 config rewrite | PARTLY | Writable config folder gives off. State inside config gives off. Nothing writable and state outside gives on. Not covered: the "not writable" test is `os.access` (G3); a same-parent directory rename (G3); and the ACP `--config PATH` file, because the check only looks at the default `paths.config_dir()` (G5). |
| F3 env through envconfig | CLOSED for `env_config` (`envconfig.py:261`, probe `None`) | Still open where a `Config` is rebuilt from `_data`: `rt/parts.py:74` `Config(copy.deepcopy(config._data))` drops the YAML snapshot. Probe: a loaded config with `AI_REX_PERMISSIONS__SANDBOX_AUTO_BASH=true`, copied like that, gives `True`. Root cause: `yaml_data=None` means "data counts as YAML", which fails open. See G6. |
| F4 sudo timeout | CLOSED | Timeout gives True (unsafe). Not installed gives False. `/usr/bin/sudo` is called by absolute path and the result is cached per process. |
| F6 `/` as argument | CLOSED | `hook_files(("/opt/guard/check", "/"))` gives `[]`; only files are protected. |
| L1 status after mode pin | CLOSED | The status property now uses `_sandbox_auto_bash()`. |
| F7 message | CLOSED | The refusal text says read+write commands are refused too. |

## Fixes required before push

### G1 (HIGH): attached-flag inline/module forms pass
`sandbox_auto.py` `_INLINE = ^(-[A-Za-z]*[cmeEp]|--eval|--print|--command|--module)$` matches only when the code or
module is the NEXT argument. Python accepts `-mguard`, `-Imguard` and `-cCODE`; node accepts `--eval=CODE`.
**Fix:** treat any short-flag cluster that contains `c`, `m`, `e`, `E` or `p` followed by more characters as
inline (`^-[A-Za-z]*[cmeEp]`, no `$`). Treat `--eval=`, `--print=`, `--command=` and `--module=` as prefixes. Add
the four probe cases to the tests.

### G2 (HIGH): a bare program name is looked up on PATH again at every hook run
`guard_hooks_protected` resolves `python3` once, at start, and checks that file. `commands.py` `_execute`
resolves the bare name again with `safe_which` on every call. Ubuntu's default `~/.profile` puts `~/.local/bin`
in front of `/usr/bin` when that folder exists, and it is user-writable. The agent creates
`~/.local/bin/python3`, and the next hook run executes it. The bash heuristic does not stop it: the command names
no rex path. **Fix:** when auto bash is pinned on, replace `argv[0]` of every pre_tool hook with the path
resolved at pin time (store it in the `HookCommand`), or require an absolute `argv[0]` in auto mode. Also refuse
auto mode if any PATH entry before the resolved program is writable.

### G3 (HIGH): "not writable" is tested with `os.access`, which the owner of the file can undo
`sandbox_auto.py` `_writable` = `os.access(path, W_OK)`. A user-owned file or folder with mode 444/555 reads as
"not writable", but the same user (the agent's bash) can `chmod u+w` it and write. This defeats both the guard
script check and the config check. A second route: a directory whose parent is writable can be renamed within
the same parent with no write permission on the directory itself. Linux checks write on the moved directory only
when the parent changes. So `cd ~/.config && mv ai-rex x && mkdir ai-rex && ... && chmod -R a-w ai-rex` gives
a new config that passes the check next session. This is from the kernel's rename rules and was not run on a
real WSL. **Fix:** "protected" must mean:
- owned by another user (normally `st_uid == 0`);
- not group- or other-writable;
- the same for every ancestor folder up to `/` (like OpenSSH `StrictModes` / `sudo` checks).

Apply it to the guard program, the script arguments, the config folder, `config.yaml` and `.env`. On a normal
install this means the owner puts the config and the guard under a root-owned path. That needs a supported config
location outside `$HOME`: an `AI_REX_CONFIG_DIR` read once at start, or `/etc/ai-rex` taking precedence when it
exists. Say it in `HOOKS.md` item 4/6.

### G4 (HIGH): a Python guard loads agent-writable code from the user site
`python3 /opt/guard/check.py` without `-I` (or `-s`) imports `~/.local/lib/python3.X/site-packages` at start. A
`usercustomize.py` or a `.pth` file there runs inside the guard. That folder is user-writable and is not a rex
path, so neither the heuristic nor G3 catches it. **Fix:** if the program's basename starts with `python`,
require `-I` in the flags, or refuse auto mode. The docs example already shows `-I`, so make it mandatory. Apply
the same idea to other interpreters: `node` loads `~/.node_modules` and `NODE_PATH`, and `perl` loads
`~/.perl5` through `local::lib` setups. The simplest rule is that only `python -I` or a directly executable guard
(compiled, or a script with an absolute shebang interpreter that runs isolated) is accepted.

## Should fix (not blocking once G1-G4 are in)

- **G5** (MEDIUM): ACP `--config PATH` (`acp/server.py:585`) reads the flag from any file, but
  `config_files_protected()` checks only `paths.config_dir()`. Record the loaded path on `Config` (`Config.load`
  knows it) and check that file, its folder and the `.env` actually used. With the default folder missing, the
  hook cwd also falls back to the shared temp folder: use `/` instead.
- **G6** (MEDIUM): fail closed in `Config`. `yaml_data=None` should mean "no YAML-only keys", not "data counts as
  YAML". Copy `_yaml_data` in `rt/parts.py:74`. Tests and embedders that want the flag pass `yaml_data`
  explicitly.
- **G7** (LOW): `HOOKS.md` line 29 still says `cwd` is "workspace the hook runs in". In auto mode the process
  runs in the config folder; reword it to "the workspace (the hook process itself may run elsewhere, see
  item 4)". Guards that open workspace files by relative path break in auto mode; one sentence in the docs is
  enough.

## Other checks

- Hook cwd change: only pre_tool hooks and only when auto bash is on. post_tool hooks and the non-auto mode keep
  the workspace. This is acceptable, see G7.
- Caching: the sudo result is cached per process (`functools.cache`), and detection is pinned per gate. No stale
  "on" is possible, because every input can only turn it off later via a mode pin. Fine.
- `own_paths` heuristic: unchanged apart from the message. It stays a convenience; G3 is the real protection.

## Pre-push scan of `7737c35..HEAD` (3 commits)

- Secrets / tokens: none.
- Personal paths, the work account name, company traces: none in added lines.
- Headers: all 6 changed `.py` files carry the MIT SPDX line, the personal copyright and `AI models:`.
- Commits `ee2f22d`, `bf666f2`, `3833caf`: author `Peter Kokosharov <peter.kokosharov@gmail.com>`, each with an
  `AI-Models:` trailer (and `Co-Authored-By: Claude`).

Verdict for the push: **FIX FIRST** (G1-G4). G5 and G6 are cheap and should go in the same round. After that, one
more short re-check of G1-G4 is enough.

Sources: branch `feat/hook-caller-ctx` at `3833caf` (read 2026-12-12); probe and test runs 2026-12-12.
