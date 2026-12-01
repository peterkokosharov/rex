# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov
# AI models: claude-sonnet-5-5
"""The guard container must not get the API key / kiko database mounted."""

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

from ai_runtime_rex.core.guard import GuardClient


def test_start_mounts_no_secret_dirs(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".config" / "ai-rex").mkdir(parents=True)
    (home / ".kiko").mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    client = GuardClient(image="test:latest", workspace=tmp_path)
    proc = MagicMock()
    proc.poll.return_value = None
    with patch("subprocess.Popen", return_value=proc) as popen, \
            patch("ai_runtime_rex.core.guard.unsupported_repo_reason", return_value=None), \
            patch.object(GuardClient, "_wait_ready"), \
            patch.object(GuardClient, "_resolve_image", return_value="test:latest"):
        client.start()
    joined = " ".join(popen.call_args[0][0])
    assert ".config/ai-rex" not in joined
    assert ".kiko" not in joined
    assert str(home) not in joined


def test_compose_has_no_secret_mounts():
    text = (Path(__file__).resolve().parent.parent / "docker-compose.yml").read_text(encoding="utf-8")
    assert ".config/ai-rex" not in text and "~/.kiko" not in text


def _mounts(args):
    return [args[i + 1] for i in range(0, len(args), 2) if args[i] == "-v"]


def test_whole_git_dir_is_mounted_read_only(tmp_path):
    """Review 2026-11-30 #4: hooks, config, submodule modules and a missing hooks dir are all covered."""
    from ai_runtime_rex.core.guard import git_protect_mounts
    assert git_protect_mounts(tmp_path) == []  # no .git: nothing to mount
    git = tmp_path / ".git"
    (git / "modules" / "sub" / "hooks").mkdir(parents=True)  # no top-level hooks dir at all
    assert _mounts(git_protect_mounts(tmp_path)) == [f"{git}:/workspace/.git:ro"]


def test_gitfile_is_mounted_read_only_with_its_gitdir(tmp_path):
    from ai_runtime_rex.core.guard import git_protect_mounts
    gitdir = tmp_path / "main" / ".git" / "worktrees" / "w"
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n", encoding="utf-8")
    ws = tmp_path / "w"
    ws.mkdir()
    (ws / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
    mounts = _mounts(git_protect_mounts(ws))
    assert f"{ws / '.git'}:/workspace/.git:ro" in mounts
    assert all(m.endswith(":ro") for m in mounts)
    if str(gitdir).startswith("/"):
        assert f"{gitdir}:{gitdir}:ro" in mounts and f"{gitdir.parent.parent}:{gitdir.parent.parent}:ro" in mounts


def test_command_includes_git_protection_after_workspace_mount(tmp_path):
    (tmp_path / ".git" / "hooks").mkdir(parents=True)
    cmd = GuardClient(image="test:latest", workspace=tmp_path)._command()
    joined = " ".join(cmd)
    assert joined.index(":/workspace:rw") < joined.index("/workspace/.git:ro")


def test_host_git_actions_do_not_block_a_real_git_dir(tmp_path):
    """Review round 2 #4: config / hook changes on the host (remote add, push -u, new hook) are normal."""
    from ai_runtime_rex.core.guard import gitprotect as gp
    git = tmp_path / ".git"
    git.mkdir()
    (git / "config").write_text("[core]\n", encoding="utf-8")
    gp.forget_git_identity(tmp_path)
    gp.record_git_identity(tmp_path)
    try:
        assert gp.check_git_identity(tmp_path) is None
        (git / "config").write_text("[remote origin]\n\turl = x\n", encoding="utf-8")
        (git / "hooks").mkdir()
        (git / "hooks" / "pre-commit").write_text("x", encoding="utf-8")
        assert gp.check_git_identity(tmp_path / ".") is None
    finally:
        gp.forget_git_identity(tmp_path)


def test_host_git_refused_when_git_dir_is_replaced(tmp_path):
    import shutil
    from ai_runtime_rex.core.guard import gitprotect as gp
    git = tmp_path / ".git"
    git.mkdir()
    gp.forget_git_identity(tmp_path)
    gp.record_git_identity(tmp_path)
    try:
        before = gp.git_identity(tmp_path)
        shutil.rmtree(git)
        other = tmp_path / "other"
        other.mkdir()
        (tmp_path / "pad").mkdir()
        git.mkdir()
        if gp.git_identity(tmp_path) != before:  # inode reuse can make the two equal on some file systems
            assert "changed" in gp.check_git_identity(tmp_path)
    finally:
        gp.forget_git_identity(tmp_path)


def test_symlink_git_compares_hook_contents(tmp_path):
    import os
    import pytest
    from ai_runtime_rex.core.guard import gitprotect as gp
    real = tmp_path / "real.git"
    (real / "hooks").mkdir(parents=True)
    ws = tmp_path / "ws"
    ws.mkdir()
    try:
        os.symlink(real, ws / ".git", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks")
    gp.forget_git_identity(ws)
    gp.record_git_identity(ws)
    try:
        assert gp.check_git_identity(ws) is None
        (real / "hooks" / "pre-commit").write_text("a", encoding="utf-8")
        assert gp.check_git_identity(ws) is not None
        gp.rearm_git_identity(ws)  # explicit user command accepts the current state
        assert gp.check_git_identity(ws) is None
        (real / "hooks" / "pre-commit").write_text("b", encoding="utf-8")  # same name, other content
        assert gp.check_git_identity(ws) is not None
    finally:
        gp.forget_git_identity(ws)


def test_hooks_path_inside_workspace_is_mounted_read_only(tmp_path):
    from ai_runtime_rex.core.guard import git_protect_mounts
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("[core]\n\thooksPath = .husky/_\n", encoding="utf-8")
    (tmp_path / ".husky" / "_").mkdir(parents=True)
    mounts = _mounts(git_protect_mounts(tmp_path))
    assert f"{(tmp_path / '.husky' / '_').resolve()}:/workspace/.husky/_:ro" in mounts
    assert f"{(tmp_path / '.husky').resolve()}:/workspace/.husky:ro" in mounts  # husky v9 parent
    (tmp_path / ".git" / "config").write_text("[core]\n\thooksPath = /elsewhere/hooks\n", encoding="utf-8")
    assert len(_mounts(git_protect_mounts(tmp_path))) == 1


def test_gitfile_with_relative_gitdir_inside_workspace_is_mounted(tmp_path):
    from ai_runtime_rex.core.guard import git_protect_mounts
    (tmp_path / "meta" / "gd").mkdir(parents=True)
    (tmp_path / ".git").write_text("gitdir: meta/gd\n", encoding="utf-8")
    assert f"{(tmp_path / 'meta' / 'gd').resolve()}:/workspace/meta/gd:ro" in _mounts(git_protect_mounts(tmp_path))


def test_guard_mode_schema_hides_write_operations():
    from ai_runtime_rex.core.config import Config
    from ai_runtime_rex.core.tools.git import GitTool
    guard = GitTool(Config({"cli": {"unsafe_local_tools": False}, "docker_guard": {"mode": "mount"}})).schema.parameters
    assert guard["properties"]["operation"]["enum"] == ["status", "diff", "log", "branch"]
    local = GitTool(Config({"cli": {"unsafe_local_tools": True}})).schema.parameters
    assert "commit" in local["properties"]["operation"]["enum"]


def test_host_git_refused_when_git_appears_or_is_swapped(tmp_path):
    from ai_runtime_rex.core.guard import gitprotect as gp
    gp.forget_git_identity(tmp_path)
    gp.record_git_identity(tmp_path)  # no .git at start
    try:
        assert gp.check_git_identity(tmp_path) is None
        (tmp_path / ".git").mkdir()
        assert gp.check_git_identity(tmp_path) is not None
        gp.record_git_identity(tmp_path)  # first record wins (a guard restart must not re-accept)
        assert gp.check_git_identity(tmp_path) is not None
    finally:
        gp.forget_git_identity(tmp_path)
    assert gp.check_git_identity(tmp_path) is None  # unrecorded workspace: not checked


def test_guard_git_writes_are_denied_with_host_message():
    import pytest
    from ai_runtime_rex.core.tools.git import GitTool
    for op in ("add", "commit", "checkout"):
        with pytest.raises(RuntimeError, match="on the host"):
            GitTool._exec_guard(MagicMock(), op, {})


def test_local_git_runs_refuse_a_git_created_after_start(tmp_path):
    from ai_runtime_rex.core.guard import gitprotect as gp
    from ai_runtime_rex.core.tools.git import _run_local_git
    gp.forget_git_identity(tmp_path)
    gp.record_git_identity(tmp_path)  # no .git at start
    try:
        (tmp_path / ".git").mkdir()
        r = _run_local_git("status", ["git", "status"], tmp_path)
        assert r["exit_code"] == 126 and "changed" in r["stderr"]
    finally:
        gp.forget_git_identity(tmp_path)


def _git(cwd, *args):
    import subprocess
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t",
           "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
    return subprocess.run(["git", "-c", "protocol.file.allow=always", *args], cwd=cwd, env=env, check=True,
                          capture_output=True, text=True)


def _superproject(tmp_path):
    """A real superproject with one submodule (its gitfile is ``sub/.git``)."""
    lib = tmp_path / "lib"
    lib.mkdir()
    _git(lib, "init", "-q")
    (lib / "f").write_text("x", encoding="utf-8")
    _git(lib, "add", "f")
    _git(lib, "commit", "-q", "-m", "i")
    ws = tmp_path / "ws"
    ws.mkdir()
    _git(ws, "init", "-q")
    _git(ws, "submodule", "add", "-q", str(lib), "sub")
    assert (ws / "sub" / ".git").is_file()
    return ws


def _start_client(ws):
    """Start a guard on ``ws`` with docker mocked; the real repository scan runs BEFORE Popen is mocked."""
    from ai_runtime_rex.core.guard import unsupported_repo_reason
    reason = unsupported_repo_reason(ws)
    client = GuardClient(image="test:latest", workspace=ws)
    proc = MagicMock()
    proc.poll.return_value = None
    with patch("subprocess.Popen", return_value=proc) as popen,             patch("ai_runtime_rex.core.guard.unsupported_repo_reason", return_value=reason),             patch.object(GuardClient, "_wait_ready"),             patch.object(GuardClient, "_resolve_image", return_value="test:latest"):
        client.start()
    return popen


def _refused(ws):
    import pytest
    from ai_runtime_rex.core.guard import gitprotect as gp
    gp.forget_git_identity(ws)
    with pytest.raises(RuntimeError, match="submodules or nested repositories") as e:
        _start_client(ws)
    assert "/local on" not in str(e.value) and "local mode" in str(e.value)


def test_guard_refuses_a_workspace_with_submodules(tmp_path):
    ws = _superproject(tmp_path)
    _refused(ws)


def test_guard_refuses_gitmodules_alone(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / ".gitmodules").write_text("", encoding="utf-8")
    _refused(tmp_path)


def test_guard_refuses_a_gitlink_in_the_index(tmp_path):
    ws = _superproject(tmp_path)
    os.remove(ws / ".gitmodules")  # the index still holds mode 160000 for ``sub``
    import shutil
    shutil.rmtree(ws / "sub")
    _git(ws, "update-index", "--add", "--cacheinfo", "160000,1111111111111111111111111111111111111111,g")
    _refused(ws)


def test_guard_refuses_a_nested_git_dir_and_a_nested_git_file(tmp_path):
    (tmp_path / "d" / "x").mkdir(parents=True)
    (tmp_path / "d" / "x" / ".git").mkdir()
    _refused(tmp_path)
    (tmp_path / "d" / "x" / ".git").rmdir()
    (tmp_path / "d" / "x" / ".git").write_text("gitdir: ../elsewhere\n", encoding="utf-8")
    _refused(tmp_path)


def test_guard_starts_on_a_plain_repo_and_on_a_worktree(tmp_path):
    from ai_runtime_rex.core.guard import gitprotect as gp
    ws = tmp_path / "plain"
    ws.mkdir()
    _git(ws, "init", "-q")
    (ws / "f").write_text("x", encoding="utf-8")
    _git(ws, "add", "f")
    _git(ws, "commit", "-q", "-m", "i")
    wt = tmp_path / "wt"
    _git(ws, "worktree", "add", "-q", str(wt))
    assert (wt / ".git").is_file()
    for w in (ws, wt):
        gp.forget_git_identity(w)
        assert gp.unsupported_repo_reason(w) is None
        assert _start_client(w).called
        gp.forget_git_identity(w)


def test_host_git_calls_of_rex_carry_the_safety_flags(tmp_path):
    import subprocess
    from ai_runtime_rex.core.procutil import SAFE_GIT_FLAGS
    from ai_runtime_rex.core.tools.git import ALWAYS_CONFIG, _local_git_args
    assert SAFE_GIT_FLAGS == ("-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}")
    assert dict(ALWAYS_CONFIG) == {"core.fsmonitor": "false", "core.hooksPath": os.devnull}
    for op in ("status", "diff"):
        assert "--ignore-submodules=all" in _local_git_args(op, {})
    from ai_runtime_rex.extras.orchestrator.orchestrator import Orchestrator
    with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
        Orchestrator.run_git(MagicMock(project_root=str(tmp_path)), ["status"])
    argv = run.call_args[0][0]
    assert argv[:5] == ["git", *SAFE_GIT_FLAGS] and argv[-1] == "status"
