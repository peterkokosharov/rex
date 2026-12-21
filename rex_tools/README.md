<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-sonnet-5-5
Licensed under MIT License
-->

# rex_tools

The safety layer and the tools of rex, as a library: permission rules (allow / ask / deny for a tool call), the
command and path checks behind them, a client for the Docker "guard" container, the file, edit, shell, git, web and
diagram tools, and a small native helper (C++ through `ctypes`, with a pure-Python fallback). Standard library plus
`rexlib` only. The examples and tests need no Docker and no network.

It does not start an agent and has no screen of its own: a host program (the rex app, or yours) calls it.

- Install: `pip install rex-tools` (it pulls `rexlib-py`). Python >= 3.12. Status 0.1.0, alpha. Not published yet:
  that command works after the release; today use it from the checkout (nothing to install, the examples find it
  themselves).
- Folder in the rex repository: `rex_tools/` (package `rex_tools/rex_tools/`, examples `rex_tools/examples/`).

## The host seam

`rex_tools.host` is the only door to the program around the library. Everything has a working default, so a plain
`import rex_tools` works alone. A host may wire these six hooks with `rex_tools.host.configure(...)`; each is a
callable, or the text `"package.module:name"` looked up again at every call. A hook left out keeps its value.

| Hook | The host provides | Default |
|---|---|---|
| `get_config` | settings object with `get(key, default)` and `set(key, value)` | an empty dict-backed object |
| `state_home` | folder for rex's own files (audit log, permission stores) | `$AI_REX_STATE_DIR`, else `~/.config/ai-rex` |
| `own_roots_base` | folders that are rex's own and protected from tool writes | `[state home]` |
| `audit_logger` | `callable(path)` returning an object with `log(action, resource, outcome, user=, details=)` | a JSONL file, one object per line |
| `http_factory` | `callable()` returning an object with `request(method, url, headers=, body=, timeout=, stream=)` | `rexlib`'s stdlib HTTP client |
| `ca_context` | `callable()` returning an `ssl.SSLContext` (for example with the operating system's certificate store) | `ssl.create_default_context()` |

`rex_tools.host.reset()` puts all defaults back (for tests).

## API tour

```python
from rex_tools import PermissionRules

rules = PermissionRules({"allow": ["bash(git status)"], "deny": ["bash(git push *)"]}, "/my/workspace", persist=False)
verdict = rules.evaluate("bash", {"command": "git push origin main"}, "local")
print(verdict.decision.value, verdict.source)      # -> deny deny
```

| Name | What it is |
|---|---|
| `PermissionRules(config, workspace, *, store_dir=None, persist=True)` | rule set of one workspace; `config` has optional `allow`, `ask`, `deny` lists and `defaults`; bad rule texts are skipped and listed in `.errors` |
| `rules.evaluate(tool, args, mode)` | decides one call; mode is `"local"`, `"guard"` or `"sandbox"`; returns a `RuleVerdict` (alias `Verdict`) |
| `RuleVerdict` | `decision` (`PermissionResult.ALLOW` / `ASK` / `DENY`), `kind`, `source` (`deny`, `ask`, `allow`, `unsafe`, `default`, `buffer`), `rule`, `reason` |
| `parse_rule(text, decision)` / `RuleParseError` | one rule such as `bash(rm -rf *)`; a broken rule raises `RuleParseError` (a `ValueError`) |
| `PermissionResult`, `PermissionDeniedError`, `PermissionAskError` | the decision enum and the two errors a host may raise from it |
| `GuardClient` (alias `Guard`), `get_guard_client(config)` | client of the Docker guard container (file operations, shell, git, copy-in/apply); needs Docker or Podman at run time |
| `create_fileops_tool`, `create_edit_tool`, `create_bash_tool`, `create_git_tool`, `create_webfetch_tool`, `create_websearch_tool`, `create_diagram_tool` | the tools (classes `FileOpsTool`, `EditTool`, `BashTool`, `GitTool`, `WebFetchTool`, `WebSearchTool`, `DiagramTool`); each is a `rexlib` `Tool` with `execute(**arguments)`; pass a settings object as `config` |
| `host`, `native`, `__version__` | the seam above; `native.backend()` says `"native"` or `"python"`; the version |

Rule syntax: `Tool(spec)`, for example `bash(ls *)`. Precedence is deny, then ask, then allow, then the allow
buffer, then the default of the mode. Details are in the docstrings of `rex_tools/permissions/rules.py`.

Bash commands are also checked against two text files, `permissions/data/bash-allow.txt` and `bash-deny.txt`. The
user's files of the same names in `state_home` and a project's `.ai-rex/bash-deny.txt` are merged over them
(`permissions/cmd_overrides.py`): the user may add allowed and denied commands, a project only denied ones, nothing removes
a shipped deny, and a malformed file fails closed. See the user guide, section 4, "Allowed and denied commands".

## Security notes

- The rules read a call and say allow, ask or deny. They look through quotes, `$(...)`, backticks, wrappers such as
  `env` and `sudo`, git options and symlinks, and refuse what they cannot check (an "unsafe" ask). They also protect
  git control files, rex's own state folders and git remote operations. Secret files and folders (`.env`, keys,
  tokens, `.ssh`, `.aws`, `.gnupg` ...; the list is `permissions/secret_paths.py`) ask before they are read, and are
  refused while permissions are switched off unless an allow rule names the file.
- The rules are NOT a sandbox by themselves. They are a gate in front of the tools. A host that skips the gate, or
  runs the tools in local mode, gets only the tools' own checks (the file tool refuses paths outside the current
  folder).
- The sandbox is the guard: file, shell and git work then runs in a Docker (or Podman) container, with only the copy
  you give it. The guard client needs Docker or Podman installed; without it
  `rex_tools.guard.engine.engine_problem` says why. Example 03 shows this check without Docker.
- A list of 249 hostile commands (`tests/breaker/`) is kept in the repository; 46 known bypasses are recorded there
  and must not grow. Do not rely on the rules alone for untrusted input.

## Run the examples and the tests

Work from the repository root (the folder that holds `rex_tools/`, `rexlib/` and `tests/`). First check
`python --version` (it must be 3.12 or newer). Nothing has to be installed for the examples.

1. Run the examples, one at a time. Each must finish with exit code 0.

   ```
   python rex_tools/examples/01_rules.py
   python rex_tools/examples/02_fileops.py
   python rex_tools/examples/03_guard_probe.py
   ```

   Expected output: `01` prints `bad rule rejected: RuleParseError`, `good rule: bash(ls *)` and seven lines
   `'<command>' -> allow|ask|deny (...)`, for example `'git push origin main' -> deny (deny)`. `02` prints
   `read:` with one line (a list of three numbered lines), `grep:` (a list with `.ssh/id_demo` and `notes.txt`),
   `outside: PermissionError`, `secret name: True`, and two lines "list (permissions off)" and "grep (permissions
   off)" that list only `notes.txt`. `03` prints `Guard is GuardClient: True`, `engine name: docker` (the name
   taken from the path `...\docker.exe` that the example passes in), four lines `default|explicit,
   installed=True|False: problem=..., explicit=...` (a missing engine is a problem in both cases; `explicit` is
   True only when `docker_guard.engine` is set) and a closing sentence that starts `the Docker guard engine
   'podman'`. It names podman, not docker, because that last call passes an explicit
   `{"docker_guard.engine": "podman"}` config; the engine name line is a separate call on a Docker path.

2. Run the tests (needs `pytest`; if `python -m pytest --version` fails, run `python -m pip install pytest` first).

   ```
   python -m pytest tests/test_rex_tools.py -q
   ```

   Expected: a line such as `NN passed` and no `failed` (a skipped test is normal: it is for the installed wheel).
   The big permission, guard and breaker tests of the rex app also cover this library; they are in `tests/`.

3. If something fails, report the command, its exit code and the last 20 lines of its output. Do not edit code.

## Status

See `STATUS.md` and `CHANGES.md`.
