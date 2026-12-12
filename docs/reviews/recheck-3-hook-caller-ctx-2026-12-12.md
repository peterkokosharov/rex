# Third re-check: sandbox auto bash trust rule (2026-12-12)

Scope: `5890540`, `0b5ece3`, `28134fb`, `008553a` after `7202350`: one trust rule in place of the case checks
(`ai_runtime_rex/core/agent/sandbox_auto.py` `parse_guard_argv` / `trusted_chain` / `trust_guard`,
`ai_runtime_rex/core/config/sysconfig.py`, `gate.py` `_pin_auto_bash`, `docs/HOOKS.md`).
Reviewer: claude-opus-5-5 (independent). Probes ran on a Windows host. Linux ownership is simulated through
the injectable `stat_fn` / `geteuid` / `realpath`.

## Verdict: FIX FIRST (small; the feature can stay in this push once these are in)

The trust rule is the right design. Every earlier finding G1-G6 is closed, and I found no way through the rule
within one session. The remaining items share one root cause: the rule checks the files the guard decision
depends on, but not two other things the decision runs on. One is the process environment the guard inherits.
The other is rex's own code and interpreter. A user-owned rex install or a startup file the agent can edit
undoes the rule from the next session on. Each fix is a few lines (T1-T3). T4 is wording.

## Tests

- FULL suite, with the installer and packaging files left out (`test_install_posix`, `test_install_rex`,
  `test_installers_ship_toolkit`, `test_root_wheel`, `test_lib_rex_dist`, `test_cgw_deploy`,
  `test_rexlib_installed`, `test_rexlib_package`, `test_kikolib_pypi`), 611 s: **4586 passed, 7 failed, 3 errors,
  34 skipped, 4 deselected, 299 subtests passed**. All 10 non-passes are installer or wheel tests in files not on
  the left-out list:
  - `test_install_ai_rex.py` x3, `test_rex_config.py` x2, `test_rexlib_import_layouts.py` x2, and 3 setup errors in
    `test_launcher_ignores_planted_modules_in_cwd[installed|checkout]` and `test_existing_pythonpath_is_kept`;
  - each fails on "py_vision_free: no local copy found" (no wheel cache), or for `test_wheel_layout_both_orders`
    on "setuptools is missing".

  None of them touches this change. Every test for the change passes (`test_auto_trust`, `test_sandbox_auto_bash`,
  `test_hook_caller_ctx`, `test_own_paths`, `test_gate`, `test_layering`, `test_app_budget`). The mypy test
  (`test_mypy_typed_modules`) skips on this machine, so the typing fix `008553a` is not checked here.

## Earlier findings against the trust rule

| # | Status | Probe |
|---|---|---|
| G1 attached `-mguard` / `-cCODE` / `--eval=` | CLOSED | `parse_guard_argv`: `-mguard`, `-Imguard`, `-cimport x`, `-I -m guard`, `node --eval=x`, `/bin/sh script`, `/usr/bin/env python3` are all refused. Only `[ABS_EXE, --long...]` and `[ABS_PYTHON, -I, ABS_SCRIPT, --long...]` pass. |
| G2 PATH re-lookup | CLOSED | Bare `python3` is refused. The gate replaces `hooks.pre_tool` with the realpath-resolved argv at pin time (probe: `('/usr/bin/python3.12', '-I', '/opt/guard/check.py')`), and `_execute` does no PATH lookup for an argv[0] that has a folder. |
| G3 `os.access` / chmod / rename | CLOSED | `trusted_chain`: user-owned 444 file refused; user-owned grandparent `/home/u` refused; sticky `/tmp` (o+w) refused; rex as root refused. Ownership up to `/` also defeats the same-parent rename, because the parent must be root-owned. |
| G4 user site in the guard | CLOSED for the guard | `python` without `-I` is refused. `-I` drops `PYTHON*` variables, user site and the script folder. |
| G5 ACP `--config` | CLOSED | `Config.load(path)` records the file actually loaded in `sources`; `trust_guard` checks those files. With no config file at all the answer is "off". |
| G6 fail-open `Config` | CLOSED | `Config(dict).get(..., yaml=True)` is `None`. `env_config` gives `None`. `rt/parts.py:74` copies `_yaml_data` and `sources`. Env-only `Config.load` gives `None` and empty sources. |
| G7 docs | CLOSED | `HOOKS.md` cwd wording. |
| env changes `hooks.on_error` / `pre_tool` | CLOSED | `AI_REX_HOOKS__ON_ERROR=ignore` makes the merged and the YAML-only values differ, so the result is "off" (`gate.py` `_pin_auto_bash`). |
| Windows | CLOSED (always off) | `trusted_chain` with no `geteuid` gives "off", `detect_sandbox` is off on Linux-only grounds, and `posixpath.isabs("C:\\...")` is False. |
| Hook cwd | CLOSED | `pre_cwd = "/"` in auto mode only. post_tool hooks and non-auto mode keep the workspace. |

## Attempts to break the rule itself

- **Symlink race between check and exec:** none found. argv is realpath'd once, and the realpath and every parent
  are root-owned and not g/o-writable, so a non-root agent cannot swap any component. A symlinked `argv[0]` named
  `python3` pointing at a non-python, or the reverse, is refused, because both names are checked.
- **Hard links:** a hard link carries the inode owner. A link to a user-owned file fails `st_uid == 0`, and nobody
  but root can create a link inside a root-owned folder. `fs.protected_hardlinks` blocks linking to root files the
  user does not own. OK.
- **Mount namespaces / FUSE:** the agent's `unshare -rm` mounts live in its own namespace and do not affect rex.
  `fusermount` refuses a mount point the user cannot write, and `/opt/guard` is root-owned. OK.
- **`/proc` paths in argv:** argv comes from a root-owned config, so the agent cannot place `/proc/self/...` there.
  Only an owner mistake could do it. OK.
- **What the guard process inherits:** the full environment of rex (`_execute` passes no `env=`; probe confirmed).
  `python -I` ignores `PYTHON*`, but not `LD_PRELOAD`, `LD_LIBRARY_PATH` or `LD_AUDIT`. A root-owned
  `[ABS_EXE]` may be a `#!/bin/bash` script: its basename is not an interpreter, so it is accepted, and
  non-interactive bash sources `BASH_ENV`. In one session rex's environment is fixed, so the agent cannot change
  it. Across sessions it can, see T1.
- **Option values that name files:** `[python, -I, /opt/guard/check.py, --policy=/home/u/p.yaml]` is accepted
  (probe). Only argv paths are chain-checked, not `--x=/abs/path` values, so a user-writable policy file passes.
  See T3.
- **rex's own code:** see T2.

## Fixes required before push

### T1 (HIGH, small): the guard inherits rex's environment
The agent has unasked bash in auto mode and can edit `~/.bashrc` / `~/.profile` (not a rex path; the guard list
does not name them). For example it adds `export LD_PRELOAD=~/x.so` or `BASH_ENV=~/x.sh`. From the next session
the trusted guard loads agent code.
**Fix:**
1. In auto mode, run pre_tool hooks with a fixed minimal environment: `env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
   "LANG": "C.UTF-8"}`. Add `HOME=/` if the guard needs a HOME.
2. In `_pin_auto_bash` refuse auto mode (status `off (LD_PRELOAD set ...)`) when rex's own environment has
   `LD_PRELOAD`, `LD_LIBRARY_PATH`, `LD_AUDIT` or `PYTHONPATH` / `PYTHONHOME` / `PYTHONSTARTUP` /
   `PYTHONUSERBASE`. These already act inside rex itself, so nothing rex checks afterwards can be trusted.

### T2 (HIGH, small check; the underlying gap is pre-existing): rex's own code is outside the rule
The guard's verdict is applied by rex. If rex's package folder, its Python, or the user site-packages that rex's
interpreter loads are user-writable, the agent patches the gate for the next session. The usual way: a portable
install or git checkout in `$HOME`, or a `usercustomize.py` / `.pth` in `~/.local/lib/python3.X/site-packages`
(rex runs without `-I`: probe `sys.flags.isolated == 0`, `no_user_site == 0`). Probe:
`fileops write .../ai_runtime_rex/core/agent/gate.py` in guard mode gives **ALLOW (default)**. The rule says
"every file the decision depends on", but rex's code is the biggest such dependency.
**Fix (auto mode only):** add `trusted_chain` checks for `Path(ai_runtime_rex.__file__).parent` (and the
`kikolib` package), for `os.path.realpath(sys.executable)`, and for `site.getusersitepackages()` when it exists
and `sys.flags.no_user_site == 0`. Otherwise the answer is "off". On a `.deb` install (`/usr/lib/...`, root-owned)
this passes without effort. Document "rex must be installed root-owned for auto bash" in `HOOKS.md`.
Separately, as its own pre-existing ticket: `own_paths` should also protect rex's install folder from tool
writes in every mode, as it does the state folder.

### T3 (MEDIUM, small): absolute paths in option values are not chain-checked
`trust_guard` adds to `depends` only argv items that are absolute paths. Also add the value of every
`--name=/abs/path` option. Simpler and stricter: refuse option values that start with `/` or `~`.

### T4 (LOW, docs)
- The guard's own data (policy files it reads, its imports outside stdlib) must also be root-owned. rex cannot
  see these, so say it in the setup recipe.
- `/etc/ai-rex/config.yaml` takes precedence over the user's config for every rex user on that Linux machine,
  not only for auto bash. A key in `/etc/ai-rex/.env` with mode 644 can be read by every local user. One sentence
  each in `HOOKS.md`.

## Pre-push scan of `7202350..HEAD` (4 commits)

- Secrets / tokens: none.
- Personal paths, the work account name, company traces: none in added lines.
- Headers: all 8 changed or new `.py` files (incl. new `core/config/sysconfig.py`, `tests/test_auto_trust.py`)
  carry the MIT SPDX line, the personal copyright and `AI models:`.
- Commits `5890540`, `0b5ece3`, `28134fb`, `008553a`: author `Peter Kokosharov <peter.kokosharov@gmail.com>`,
  each with an `AI-Models:` trailer (and `Co-Authored-By: Claude`).

## Push advice

FIX FIRST, with small items. T1 is about ten lines in `commands.py` / `gate.py` and T2 about ten lines in
`_pin_auto_bash`, both reusing `trusted_chain`. T3 is three lines. After that the feature can go in this push;
one short re-check of T1-T3 is enough. If the owner wants to push today without them, the alternative is to
leave the auto-bash path inert: keep the code, but make `_pin_auto_bash` return off with "not yet released". The
caller-context part (payload fields, docs) is ready either way.

Sources: branch `feat/hook-caller-ctx` at `008553a` (read 2026-12-12); probe and test runs 2026-12-12.

## Recheck 4 (commit `7a1638d`): PUSH OK

- **T1 CLOSED.** `bad_environment` refuses `LD_PRELOAD`, `LD_AUDIT`, any `LD_*` or `PYTHON*` variable, `BASH_ENV`
  and `ENV`. A real hook process run with `pre_env` set saw only `HOME`, `LANG`, `LC_ALL` and `PATH`; the test
  added `SYSTEMROOT` only so that Python would start on Windows. Without `pre_env`, inherited variables reach the
  hook, so the earlier behaviour is unchanged outside auto mode.
- **T2 CLOSED.** `rex_code_paths` adds the `ai_runtime_rex` / `kikolib` / `rexlib` package folders, the realpath
  of `sys.executable`, and the user site-packages folder when Python loads it (it is skipped with
  `no_user_site`). A user-owned rex path gives off (`/home/u: owned by uid 1000`).
- **T3 CLOSED.** `--policy=/home/u/p.yaml` gives off (chain check fails), `~/p.yaml` and `rel/p.yaml` are refused,
  and `/etc/guard/p.yaml` passes when root-owned. A bare `--policy=p.yaml` passes too. That is acceptable:
  hooks run with cwd `/`, which is root-owned, so nothing can be planted there.
- **T4 CLOSED** (HOOKS.md).
- **LOW, not blocking:**
  - only the package folders and their parents are checked, not every subfolder or file inside them (a
    `.deb`/root install is uniform);
  - `GCONV_PATH` and `MALLOC_*`-type loaders are not refused;
  - `PYTHONIOENCODING` / `PYTHONUTF8` in rex's environment turn auto mode off (fails closed, but may surprise the
    owner: worth one line in the docs).
- **Tests:** `test_auto_trust`, `test_sandbox_auto_bash`, `test_hook_commands`, `test_gate`, `test_layering`,
  `test_code_shape`, `test_app_budget`, `test_cognitive_complexity`: **166 passed, 1 skipped, 8 subtests passed,
  1 warning**.
- **Pre-push scan of `7a1638d`:** no secrets, personal paths or company traces. All 5 changed `.py` files have
  the MIT, personal copyright and `AI models:` headers. Author is the gmail identity, with an
  `AI-Models: claude-sonnet-5-5` trailer.

Verdict: **PUSH OK.**
