# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov
# AI models: claude-sonnet-5-5
"""The guard container must not get the API key / kiko database mounted."""

from pathlib import Path
from unittest.mock import MagicMock, patch

from runtimelib.guard import GuardClient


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


def test_git_hooks_and_config_are_mounted_read_only(tmp_path):
    """Review 2026-11-30 #4: the guard must not be able to plant host-executed git code."""
    from ai_runtime_rex.core.guard import git_protect_mounts
    assert git_protect_mounts(tmp_path) == []  # no .git: nothing to protect
    git = tmp_path / ".git"
    (git / "hooks").mkdir(parents=True)
    (git / "config").write_text("[core]\n", encoding="utf-8")
    args = git_protect_mounts(tmp_path)
    mounts = [args[i + 1] for i in range(0, len(args), 2) if args[i] == "-v"]
    assert f"{git / 'hooks'}:/workspace/.git/hooks:ro" in mounts
    assert f"{git / 'config'}:/workspace/.git/config:ro" in mounts
    assert all(m.endswith(":ro") for m in mounts) and len(mounts) == 2  # absent config.worktree not mounted


def test_command_includes_git_protection_after_workspace_mount(tmp_path):
    (tmp_path / ".git" / "hooks").mkdir(parents=True)
    cmd = GuardClient(image="test:latest", workspace=tmp_path)._command()
    joined = " ".join(cmd)
    assert joined.index(":/workspace:rw") < joined.index("/workspace/.git/hooks:ro")
