# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-opus-5-5, claude-sonnet-5-5, claude-sonnet-5-6
# Licensed under MIT License

"""Git tool: runs on the host (the guard container has no repository, see guard/copyin)."""

from __future__ import annotations

import copy
import os
import re
from pathlib import Path
from typing import Any

from rexlib.tools.base import Tool, ToolSchema
from .guard import get_guard_client
from .guard.copyhooks import sync_before_git
from rex_tools.host import Config
from rexlib.proc import safe_which
from rexlib.privilege import refuse_spawn


_PARAMETERS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "operation": {
            "type": "string",
            "enum": ["status", "diff", "add", "commit", "log", "branch", "checkout"],
            "description": "Git operation to perform",
        },
        "cwd": {
            "type": "string",
            "description": "Working directory",
            "default": ".",
        },
        "message": {
            "type": "string",
            "description": "Commit message (for commit operation)",
        },
        "files": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Files to stage (for add) or diff",
        },
        "staged": {
            "type": "boolean",
            "description": "Show staged diff (for diff operation)",
            "default": False,
        },
        "max_count": {
            "type": "integer",
            "description": "Max commits to show (for log operation)",
            "default": 10,
        },
        "oneline": {
            "type": "boolean",
            "description": "Use oneline format (for log operation)",
            "default": True,
        },
        "all_branches": {
            "type": "boolean",
            "description": "Show all branches (for branch operation)",
            "default": False,
        },
        "branch": {
            "type": "string",
            "description": "Branch name (for checkout operation)",
        },
        "create": {
            "type": "boolean",
            "description": "Create new branch (for checkout operation)",
            "default": False,
        },
        "author": {
            "type": "string",
            "description": "Author for commit (optional)",
        },
    },
    "required": ["operation"],
}


class GitTool(Tool):
    """Git operations tool: always on the host, after the guard copy was synced (or at once in local mode)."""

    def __init__(self, config: Config | None = None) -> None:
        schema = ToolSchema(
            name="git",
            description=(
                "Repository state and history: status, diff (files, staged), log (max_count, oneline), branch.\n"
                "Use log and diff to learn what changed recently and why.\n"
                "add, commit and checkout change the repository: only when the user asked for it.\n"
                'Example: {"operation": "log", "max_count": 15, "oneline": true}'
            ),
            parameters=copy.deepcopy(_PARAMETERS),
        )
        super().__init__("git", "Git operations on the host", schema)
        self._config = config
        self._guard: Any = None

    def _get_guard(self) -> Any:
        if self._guard is None:
            self._guard = get_guard_client(self._config)
        return self._guard

    def _local(self) -> bool:
        return bool(self._config and self._config.get("cli.unsafe_local_tools"))

    _synced = False  # before_gate has synced for the coming call: no second sync between the hook and the call

    def before_gate(self) -> None:
        if not self._local():
            sync_before_git()  # the pre_tool hook judges the host worktree
            self._synced = True

    def execute(self, **kwargs: Any) -> Any:
        operation = kwargs.pop("operation")
        if self._local():
            return self._exec_local(operation, **kwargs)  # /local: the host repository, no container, no sync
        return self._exec_copy(operation, kwargs)

    def _exec_copy(self, operation: str, kwargs: dict[str, Any]) -> Any:
        """Copy mode: the container works on a copy, so git runs on the host, after the container's changes
        were synced (and only validated ones landed). Same checked command lines as the local tools."""
        synced, self._synced = self._synced, False
        if not synced:
            sync_before_git()
        return self._exec_local(operation, root=Path(self._get_guard().workspace), **kwargs)

    def _exec_local(self, operation: str, root: Path | None = None, **kwargs: Any) -> Any:
        from .fileops import resolve_in_workspace
        root = (root or Path.cwd()).resolve()
        cwd = resolve_in_workspace(kwargs.pop("cwd", ".") or ".", root)
        args = _local_git_args(operation, kwargs)
        return _run_local_git(operation, args, cwd)


def _diff_args(kwargs: dict[str, Any]) -> list[str]:
    args = ["git", "diff", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all"]
    if kwargs.get("staged"):
        args.append("--staged")
    files = _safe_files(kwargs.get("files"))
    if files:
        args += ["--", *files]
    return args


def _add_args(kwargs: dict[str, Any]) -> list[str]:
    files = _safe_files(kwargs.get("files"))
    if not files:
        raise ValueError("git add needs at least one file")
    return ["git", "add", "--", *files]


def _commit_args(kwargs: dict[str, Any]) -> list[str]:
    args = ["git", "commit", "-m", kwargs.get("message", "")]
    author = kwargs.get("author")
    if author:
        args += ["--author", author]
    return args


def _log_args(kwargs: dict[str, Any]) -> list[str]:
    args = ["git", "log", f"-n{int(kwargs.get('max_count', 10))}", "--no-show-signature"]
    if kwargs.get("oneline", True):
        args.append("--oneline")
    return args


def _branch_args(kwargs: dict[str, Any]) -> list[str]:
    return ["git", "branch"] + (["-a"] if kwargs.get("all_branches") else [])


def _switch_args(kwargs: dict[str, Any]) -> list[str]:
    branch = _safe_branch(kwargs.get("branch", ""))
    # `git switch` only ever changes branches. `git checkout <x>`
    # with x = "." or a file path would discard uncommitted work.
    return ["git", "switch"] + (["-c"] if kwargs.get("create") else []) + [branch]


_LOCAL_ARGS = {
    "status": lambda kwargs: ["git", "status", "--porcelain=v1", "-b", "--ignore-submodules=all"],
    "diff": _diff_args, "add": _add_args, "commit": _commit_args, "log": _log_args, "branch": _branch_args,
    "checkout": _switch_args,
}


def _local_git_args(operation: str, kwargs: dict[str, Any]) -> list[str]:
    """The checked git command line for ``operation``; ValueError for an unknown one or bad arguments."""
    build = _LOCAL_ARGS.get(operation)
    if build is None:
        raise ValueError(f"Unknown git operation: {operation}")
    return build(kwargs)


def _run_local_git(operation: str, args: list[str], cwd: Path) -> dict[str, Any]:
    """Run checked ``args``. Never a git.exe planted in the workspace."""
    import subprocess
    try:
        refuse_spawn()  # never started by an elevated process
    except PermissionError as exc:
        return {"exit_code": 1, "stdout": "", "stderr": str(exc)}
    git = safe_which("git", exclude=(cwd,))
    if git is None:
        return {"exit_code": 127, "stdout": "", "stderr": "git not found on PATH"}
    read_only = operation in READ_OPS
    pairs = list(ALWAYS_CONFIG)
    if read_only:
        pairs += READ_CONFIG
    env = git_env(pairs, read_only=read_only)
    if read_only:  # the repository's own filter drivers would run on status / diff
        env = git_env(pairs + repo_filter_overrides(git, cwd, env), read_only=True)
    try:
        p = subprocess.run(args, executable=git, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, errors="replace", timeout=GIT_TIMEOUT)
    except subprocess.TimeoutExpired:
        return {"exit_code": 124, "stdout": "", "stderr": f"git {operation} timed out after {GIT_TIMEOUT:g}s"}
    return {"exit_code": p.returncode, "stdout": p.stdout, "stderr": p.stderr}


GIT_TIMEOUT = 120.0
# The one list of read operations: the permission rules (core/permissions/rules.py) read it too.
READ_OPS = frozenset({"status", "diff", "log", "branch"})
# Every git call: no fsmonitor hook (core.fsmonitor can name any command).
# and no hooks from the repository (rex's own git calls never run them; commits in your own shell still do).
ALWAYS_CONFIG: tuple[tuple[str, str], ...] = (("core.fsmonitor", "false"), ("core.hooksPath", os.devnull))
# Read operations are auto-allowed: nothing they do may run a command configured by the repository.
READ_CONFIG: tuple[tuple[str, str], ...] = (
    ("diff.external", ""),
    ("log.showSignature", "false"),
    ("core.pager", "cat"),
)
_FILTER_KEY = re.compile(r"^filter\.(.+)\.(clean|smudge|process)$", re.IGNORECASE)
_REPO_SCOPES = ("local", "worktree")


def git_env(pairs: Any, read_only: bool = False, base: Any = None) -> dict[str, str]:
    """Environment for one git call: ``pairs`` appended as GIT_CONFIG_KEY_n/VALUE_n (they beat every config
    file, like ``-c``). Read operations also take no optional locks and never page."""
    env = dict(os.environ if base is None else base)
    try:
        n = max(0, int(env.get("GIT_CONFIG_COUNT", "0")))
    except ValueError:
        n = 0
    for key, value in pairs:
        env[f"GIT_CONFIG_KEY_{n}"] = key
        env[f"GIT_CONFIG_VALUE_{n}"] = value
        n += 1
    env["GIT_CONFIG_COUNT"] = str(n)
    if read_only:
        env["GIT_OPTIONAL_LOCKS"] = "0"
        env["GIT_PAGER"] = "cat"
    return env


def repo_filter_overrides(git: str, cwd: Any, env: dict[str, str]) -> list[tuple[str, str]]:
    """``(key, "")`` for every filter driver command set in the repository's own config (local / worktree).

    An empty command switches the driver off. Drivers from the user's global or the system config (git-lfs)
    stay: they are the user's own. Without ``--show-scope`` (git < 2.26) every filter driver is switched off.
    """
    import subprocess
    scoped = True
    try:
        p = subprocess.run([git, "config", "--list", "--show-scope", "-z"], executable=git, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=30)
        if p.returncode != 0:
            scoped = False
            p = subprocess.run([git, "config", "--list", "-z"], executable=git, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    raw = p.stdout if isinstance(p.stdout, bytes) else str(p.stdout or "").encode()
    tokens = raw.decode("utf-8", errors="replace").split("\0")
    out: list[tuple[str, str]] = []
    step = 2 if scoped else 1
    for i in range(0, len(tokens) - step + 1, step):
        scope = tokens[i] if scoped else "local"
        key = tokens[i + step - 1].split("\n", 1)[0]
        if scope in _REPO_SCOPES and _FILTER_KEY.match(key) and (key, "") not in out:
            out.append((key, ""))
    return out


def _safe_branch(branch: Any) -> str:
    """Branch name for `git switch`; option-like names and '..' are rejected."""
    if not isinstance(branch, str) or not branch.strip():
        raise ValueError(f"invalid branch name: {branch!r}")
    if (
        branch.startswith(("-", "/", "~"))
        or branch in (".", "..")
        or ".." in branch
        or "\\" in branch
        or ":" in branch
        or branch.endswith(("/", "."))
        or any(c.isspace() or ord(c) < 32 for c in branch)
    ):
        raise ValueError(f"invalid branch name: {branch!r}")
    # No "existing path" check: `git switch` never treats its argument as a
    # path, so a branch named like a file or directory is harmless.
    return branch


def path_escapes(raw: str) -> bool:
    """A file argument that is absolute, ``~``, has a NUL, or climbs out by ``..`` (either slash), by its text alone."""
    import posixpath
    from .fileops import _is_absolute_like
    if "\x00" in raw or raw.startswith("~") or _is_absolute_like(raw):
        return True
    return posixpath.normpath(raw.replace("\\", "/")).split("/")[0] == ".."


def _safe_files(files: Any) -> list[str]:
    """File arguments for git; entries that look like options are rejected.

    Without this a model could pass e.g. ``--output=/x`` to ``git diff`` or
    ``--exec`` style flags. A ``--`` separator is added by the callers too.
    There is deliberately no push operation in this tool.
    """
    if not files:
        return []
    if isinstance(files, str):
        files = [files]
    out = []
    for f in files:
        if not isinstance(f, str) or not f:
            raise ValueError(f"invalid file entry: {f!r}")
        if f.startswith("-"):
            raise ValueError(f"file entries must not start with '-': {f!r}")
        if path_escapes(f):
            raise ValueError(f"file entries must stay inside the workspace: {f!r}")
        out.append(f)
    return out


def create_git_tool(config: Config | None = None) -> GitTool:
    return GitTool(config)