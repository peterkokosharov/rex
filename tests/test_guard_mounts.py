# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov
# AI models: claude-sonnet-5-5
"""The guard container must not get the API key / kiko database mounted."""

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


def test_host_git_refused_when_git_changed_since_guard_start(tmp_path):
    from ai_runtime_rex.core.guard import gitprotect as gp
    git = tmp_path / ".git"
    git.mkdir()
    (git / "config").write_text("[core]\n", encoding="utf-8")
    gp.forget_git_identity(tmp_path)
    gp.record_git_identity(tmp_path)
    try:
        assert gp.check_git_identity(tmp_path) is None
        (git / "config").write_text("[core]\n\tfsmonitor = evil\n", encoding="utf-8")
        assert "changed" in gp.check_git_identity(tmp_path)
        (git / "config").write_text("[core]\n", encoding="utf-8")
        assert gp.check_git_identity(tmp_path / ".") is None
        (git / "hooks").mkdir()
        (git / "hooks" / "pre-commit").write_text("x", encoding="utf-8")
        assert gp.check_git_identity(tmp_path) is not None
    finally:
        gp.forget_git_identity(tmp_path)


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


def test_local_git_runs_refuse_changed_git(tmp_path):
    from ai_runtime_rex.core.guard import gitprotect as gp
    from ai_runtime_rex.core.tools.git import _run_local_git
    (tmp_path / ".git").mkdir()
    gp.record_git_identity(tmp_path)
    try:
        (tmp_path / ".git" / "config").write_text("[core]\n\tfsmonitor = x\n", encoding="utf-8")
        r = _run_local_git("status", ["git", "status"], tmp_path)
        assert r["exit_code"] == 126 and "changed" in r["stderr"]
    finally:
        gp.forget_git_identity(tmp_path)
