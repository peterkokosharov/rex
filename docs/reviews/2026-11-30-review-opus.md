# rex review 2026-11-30 (Opus, independent, read-only)

Reviewer: claude-opus-5-5. Branch `refactor/ai-runtime-rex`, head `09c4b74`. No files changed except this report.

## Verdict

**READY AFTER FIXES**

The core loop, tool-call pipeline, permission gate and bash deny-parser are in good shape: I probed about 80
bash bypass candidates (quoting, wrappers, `eval`, `sh -c`, `xargs`, `$IFS`, line continuations, substitutions,
NBSP) and the deny rules caught all real ones. The code-shape test and allowlist are in place and green. What
holds it back: one confirmed deny-rule bypass for `webfetch`, Ctrl+C that cannot stop `!` commands or a stalled
model stream, the Docker guard mounting `.git` read-write (so the "container is the boundary" claim has a hole),
and some docs drift about where the install records the shell.

## Findings

| # | Sev | file:line | What | Concrete fix |
|---|-----|-----------|------|--------------|
| 1 | MEDIUM | ai_runtime_rex/core/permissions/rules.py:222-224 (`_host`) | The host parser does not match `urllib.parse.urlsplit`, which `webfetch` uses to connect. Verified: `_host("http://a@b@evil.com/")` = `b@evil.com`, but urlsplit `.hostname` = `evil.com`. A `webfetch(domain:evil.com)` deny rule then falls back to ASK (guard default). With an allow rule such as `webfetch(https://*)` the call is **ALLOWED** to the denied host. A trailing dot (`http://evil.com./`) also gets past the deny rule. | Get the host with `urlsplit(url).hostname` (wrapped in try/except ValueError), then `.rstrip(".")`. Use the same function in `check_redirect`. Add tests for `a@b@host`, `host.`, and `user:pw@host`. |
| 2 | MEDIUM | ai_runtime_rex/core/agent/loop.py:146-147 with runtime/__main__.py:305, runtime/repl_commands.py:437, ai_runtime_rex/core/cli/shell.py:76 | The REPL's first chat installs the loop's SIGINT handler for good. After that, Ctrl+C never raises KeyboardInterrupt: (a) a `! command` (run_tree, 120 s timeout) can no longer be stopped, because `_guarded(..., interrupt=False)` waits for a KeyboardInterrupt that never comes; (b) Ctrl+C at the prompt prints `[Interrupted]` and does not clear the line. | Install the handler only around `loop.run()` (save and restore in `_cmd_chat`, or a context manager in `AgentLoop.run`). Alternatively, give `run_shell` the loop's cancel event. |
| 3 | MEDIUM | ai_runtime_rex/core/agent/llm_turn.py:120-123; ai_runtime_rex/core/llm/client.py:31 | The interrupt is checked only between stream chunks. If the endpoint stalls, Ctrl+C has no effect until the 600 s socket timeout. On Windows a blocking recv is never interrupted. A second Ctrl+C is ignored too (`interrupt()` returns early when the event is already set). | A second Ctrl+C within a few seconds raises KeyboardInterrupt (restore `default_int_handler` on the first one). Or read the stream on a worker thread and wait on `_interrupt_event`. |
| 4 | MEDIUM | ai_runtime_rex/core/guard/__init__.py:123 | The guard mounts the whole workspace `rw`, including `.git/`. In guard mode, writes and bash are allowed by default. A prompt-injected command can therefore plant `.git/hooks/*` or change `.git/config` (`core.fsmonitor`, `core.sshCommand`), and that code runs on the **host** at the user's next git command. This undermines "the container is the boundary". The `permissions.protected` default (`.git/**`, ...) in docs/DESIGN-orchestration.md 5.4 is not implemented. | Add `-v <ws>/.git:/workspace/.git:ro` when `.git` is a directory, plus a git-only writable path if commits in the guard must work. Or implement `permissions.protected` with ASK for `.git/**`, `.ai-rex/**`, `AGENTS.md`, `.vscode/**`. |
| 5 | MEDIUM | docs/AI-REX.md:137, :223, :81; docs/USAGE.md:57; ai_runtime_rex/core/tools/bash.py:72 (comment) | The docs say the install records the shell in `<install>\ai-rex.json`. The code (scripts/install_ai_rex.py docstring, runtime/shellsetup.py:14-17, :44) writes `[tools] shell/shell_path` in `<install>\rex.config`; `ai-rex.json` is only a read fallback for old installs. | Change the three doc places and the bash.py comment to "`<install>\rex.config` `[tools]` (older installs: `ai-rex.json`, read only)". Rebuild the HTML docs if there are any. |
| 6 | LOW | ai_runtime_rex/core/agent/gate.py:268-282 | "Always for the folder" on a file in the workspace root offers the folder `.`, meaning write to the whole workspace. That includes `.git/hooks`, `.vscode/tasks.json` and `Makefile`, which give host code execution in local mode. | Never offer the workspace root as the folder, or exclude `.git/**` (and the protected set) from buffer coverage in `AllowBuffer.covers`. |
| 7 | LOW | ai_runtime_rex/core/tools/fileops.py:346-357 | `grep` compiles a model-supplied regex with no limit. A catastrophic pattern (`(a+)+$`) on a large file hangs the host process, and Ctrl+C cannot interrupt the C regex engine. | Limit the pattern length and line length (lines are already cut to 300 chars on output; cut them before the search as well), or run the grep on a worker thread with a deadline. |
| 8 | LOW | ai_runtime_rex/core/tools/bash.py:413, :423, :525 | `timeout` from the model is not validated. `null` or a non-number fails after the process has started ("could not convert"), negative values kill at once, and there is no upper bound. | `timeout = clamp(float(kwargs.get("timeout") or 30), 1, MAX)`, checked before the process starts. Same for the guard path. |
| 9 | LOW | ai_runtime_rex/core/permissions/bash_parse.py (deny for git) | `bash(git push*)` deny is bypassed by `git -C . push` and `git --no-pager push` (verified: ALLOW in guard mode). The local `blocks_git_push` regex catches them, but the guard path has no equivalent (network off by default limits the impact). | Normalise git global options (`-C x`, `-c k=v`, `--no-pager`, `--git-dir=`) in `deny_subjects`, as the wrappers are already stripped. |
| 10 | LOW | ai_runtime_rex/core/tools/bash.py:313-314, runtime/setup.py:155-157 | `--shell bash` sets only `tools.shell`. A `tools.shell_path` left over from the YAML config or `AI_REX_TOOLS__SHELL_PATH` that points to another shell is then used as "Git Bash". Verified: `resolve_shell('bash', path=...powershell.exe)` returns `Shell('bash', powershell.exe, 'Git Bash')`. | Clear `tools.shell_path` when `--shell` or `AI_REX_SHELL` sets the choice, or have `_exact_shell` check that the path's basename fits the choice. |
| 11 | LOW | ai_runtime_rex/core/permissions/rules.py (bash rules with `--shell powershell|cmd`) | Deny and ask scanning is POSIX-only. With PowerShell or cmd as the local shell, `iex`, `& {}`, `cmd /c` and `Remove-Item` are not unwrapped. Allow stays safe (the safe-character whitelist holds for all three shells), but deny is weaker than the docs suggest. | Say so in docs/AI-REX.md (the permissions section), or make bash deny rules ASK whenever the shell kind is not POSIX. |
| 12 | LOW | ai_runtime_rex/core/tools/bash.py:583-589 | The secret scrub misses common names such as `*_PASS` (`DB_PASS`, `SMTP_PASS`) and `*_PWD` (not `PWD` itself). | Add the suffixes `_PASS` and `_PWD` (keep `PWD`/`OLDPWD` in `_NOT_SECRET_NAMES`). |
| 13 | LOW | ai_runtime_rex/core/permissions/rules.py:227-242 vs symlinks | Fileops deny rules match the lexical path only. A symlink in the workspace (`link -> secrets`), made by bash (allowed by default in guard mode), gets past `fileops(read:secrets/**)`. Documented as best effort, but not this case. | Match deny rules against the lexical path and the `realpath` (DESIGN 5.4 already says so). |
| 14 | LOW | tests/conftest.py:48-53 | The autouse fixture imports the deprecated `runtimelib.*` and emits a DeprecationWarning in every run. It will break when the shim is removed "in the next release". | Import `ai_runtime_rex.core.config.config` / `.agent.instructions` / `.config.paths` instead. |

## What I checked

- **Core loop** (`core/agent/loop.py`, `llm_turn.py`, `tool_calls.py`, `markup.py`): step budget and interrupt
  reset per request, sticky `cancel()`, every tool call answered (also on interrupt), truncation retry, nudges,
  tool-call delta merge (missing index or id), result header that the content cannot fake. Streaming is
  append-only: `StreamGuard` holds markup lines and shows them later, it never rewrites them. No bugs found
  beyond #2 and #3.
- **Gate and rules** (`gate.py`, `rules.py`, `bash_parse.py`, `allow_buffer.py`, `store.py`): precedence
  deny > hook-deny > ask > allow > buffer > default, a broken asker counts as deny, `allow_always` exact rules
  are glob-escaped, the buffer folder is protected, realpath is used in the buffer. A scripted probe of about 80
  bash bypass strings in local and guard mode found only #9. Webfetch probe: #1.
- **Tools**: bash (shell choice for auto/bash/powershell/cmd, Git Bash env-passing of the command, cmd `/d /s /c`,
  PowerShell `-EncodedCommand`, job object and process-group kill, env scrub, git-push guard rail), fileops
  (realpath confinement, absolute-path refusal on both OS styles, glob `..` refusal, symlink filtering of results),
  git (option-injection checks, hooks/fsmonitor/filter neutralised for read operations, no git.exe planted in the
  workspace), webfetch (SSRF: all resolved IPs checked, pinned IP, NAT64/mapped IPv4, no proxies, redirects
  checked again), MCP (name sanitising, unique split, duplicate refusal, `readOnlyHint` trusted only with
  `--mcp-trust-readonly`, internal args stripped, output bounded and control characters removed).
- **Secrets**: rex.config refuses key-like names (only `api_key_env`), `mask_secrets` for display, no
  Authorization header printed, the guard container gets no host config mounts, the local bash env is scrubbed.
  No API-key leak found.
- **Portability**: Windows-only steps are guarded (`os.name == "nt"`, job object, `cygpath` only in the prompt
  note), POSIX shell choice per OS, pathlib/realpath used throughout, platform-specific tests skip with a reason.
- **Code shape**: `tests/test_code_shape.py` (file <= 500, function <= 60, params <= 7) with a shrink-only ALLOWED
  list of 15 entries, rexlib without allowances, scanner self-test. It passes, so there are no new violations.
  Not scanned: `tools/` (dev, small), shims, the extension-less shell launchers (all small).
- **Docs vs install**: README "Install and run", install.sh options (`--bin-dir`, `--yes`, `--keep-old`,
  `--no-check`, DEST), `uninstall.cmd`/`uninstall.sh`, the installer writes `install.cmd`/`uninstall.cmd` into
  DEST, and the CLI flags in README quick start exist. Drift: #5.
- **Tests**: business logic and integration (gate, rules golden file, local safety, guard handlers, install
  scripts, gateway end-to-end with a fake CLI), not boilerplate. All 33 skip markers are platform, optional-tool
  or live-endpoint conditions with reasons. About 40 tests use `time.sleep` (process and timeout tests), which
  carries some flakiness risk on slow CI but no failures were seen. Gaps: the cases in #1, #2, #3, #9 and #10.

## Test result

Command: `.venv-test/Scripts/python.exe -m pytest -q -p no:cacheprovider < /dev/null` (Windows 11, Python venv
`.venv-test`).

Raw: `3523 passed, 26 skipped, 4 deselected, 8 warnings, 259 subtests passed in 717.95s (0:11:57)`, exit code 0.
No failures, nothing flaky on this run.

Targeted run: `tests/test_code_shape.py tests/test_no_hardcoded_paths.py tests/test_ai_header.py`: 7 passed,
1 warning (finding #14).
