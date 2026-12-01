<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-sonnet-5-5
Licensed under MIT License
-->

# Changelog

## 0.4.0 (2026-12-01)

**Guard: copy mode is the only mode.** The container works on a copy of the workspace in a private engine volume and
rex syncs validated changes back (end of each turn, `/sync`, before a rex `git` call, end of the session). The old
bind-mount mode is removed: `docker_guard.mode = mount` is now an error that names the change. Removed with it:
the read-only `.git` mounts, the git control-file watcher, the guard `git.*` calls and the nested-repo scan (about
1500 lines of code and tests). Added: the sync manifest lives in a second volume outside `/workspace`; held and
conflicting container versions are cleaned up at start (`copy_keep_sessions` 10, `copy_keep_days` 7); `/sync` is shown
in the REPL banner; sub-agent worktree bind mounts (`SandboxManager.get_container_mounts`) are refused in guard mode.
Rebuild the guard image after updating. See `docs/guard-docker.md`.

**Fixed: pasting several lines into `rex rt`** is one prompt, not one prompt per line (bracketed paste where the
terminal sends it, otherwise lines that arrive within a few milliseconds). The paste is shown collapsed in the input
line as `[Pasted text +N lines]` and sent whole, like Claude Code. The `rex rt` prompt is now `rex> `.

**Changed: `rex cli` (the terminal UI) is not shipped in this release** (a mockup: dialogs do not work, no chat).
`rex cli` prints "not available in this release, use `rex rt`"; it is gone from the help, `rex doctor` and the docs.
The code stays.

**Version** is 0.4.0 (`ai_runtime_rex.__version__`; `pyproject.toml`, the zip and the deb read it from there).
`rexlib-py` keeps its own version.
