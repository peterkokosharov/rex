# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov
# AI models: claude-sonnet-5-5
"""The host's git control files are snapshotted at guard start and restored when a guard call changes them
(audit 2026-11-30 #1: ``/workspace/.GIT/hooks/...`` reaches the host past the read-only ``.git`` mount)."""

from unittest.mock import patch

import pytest

from ai_runtime_rex.core.guard import GuardClient, GuardTampered
from ai_runtime_rex.core.guard import gitprotect as gp
from ai_runtime_rex.core.guard import gitwatch as gw


def _repo(tmp_path, hooks_path=None):
    ws = tmp_path / "ws"
    git = ws / ".git"
    (git / "hooks").mkdir(parents=True)
    (git / "info").mkdir()
    (git / "hooks" / "pre-push").write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
    (git / "hooks" / "pre-commit.sample").write_text("sample", encoding="utf-8")
    (git / "info" / "exclude").write_text("*.log\n", encoding="utf-8")
    (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    cfg = "[core]\n\tbare = false\n"
    if hooks_path:
        cfg += f"\thooksPath = {hooks_path}\n"
        (ws / hooks_path).mkdir(parents=True)
        (ws / hooks_path / "pre-commit").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (git / "config").write_text(cfg, encoding="utf-8")
    return ws


@pytest.fixture
def watch(tmp_path):
    ws = _repo(tmp_path)
    gp.forget_git_identity(ws)
    gp.record_git_identity(ws)
    w = gw.GitWatch(ws)
    yield w
    gp.forget_git_identity(ws)


def test_unchanged_repo_is_quiet(watch):
    (watch.workspace / ".git" / "HEAD").write_text("ref: refs/heads/dev\n", encoding="utf-8")  # user's checkout
    (watch.workspace / ".git" / "hooks" / "x.sample").write_text("s", encoding="utf-8")
    assert watch.check(deep=True) is None


def test_planted_hook_is_removed_and_named(watch):
    hook = watch.workspace / ".git" / "hooks" / "pre-commit"
    hook.write_text("EVIL", encoding="utf-8")  # what /workspace/.GIT/hooks/pre-commit does on the host
    msg = watch.check()
    assert msg and "SECURITY" in msg and str(hook) in msg and "(added)" in msg
    assert not hook.exists()


def test_changed_config_and_hook_are_restored_byte_for_byte(watch):
    git = watch.workspace / ".git"
    before = (git / "config").read_bytes(), (git / "hooks" / "pre-push").read_bytes()
    (git / "config").write_text("[core]\n\tfsmonitor = evil\n", encoding="utf-8")
    (git / "hooks" / "pre-push").write_text("EVIL", encoding="utf-8")
    msg = watch.check()
    assert "config" in msg and "pre-push" in msg
    assert ((git / "config").read_bytes(), (git / "hooks" / "pre-push").read_bytes()) == before


def test_removed_hook_and_info_file_are_put_back(watch):
    git = watch.workspace / ".git"
    (git / "hooks" / "pre-push").unlink()
    (git / "info" / "exclude").write_text("x", encoding="utf-8")
    (git / "info" / "attributes").write_text("* filter=evil\n", encoding="utf-8")
    msg = watch.check()
    assert "(removed)" in msg and (git / "hooks" / "pre-push").is_file()
    assert (git / "info" / "exclude").read_text(encoding="utf-8") == "*.log\n"
    assert not (git / "info" / "attributes").exists()


def test_once_tampered_it_stays_tampered(watch):
    (watch.workspace / ".git" / "hooks" / "post-commit").write_text("EVIL", encoding="utf-8")
    first = watch.check()
    assert first and watch.check() == first


def test_hooks_path_folder_inside_the_workspace_is_watched(tmp_path):
    ws = _repo(tmp_path, ".githooks")
    gp.forget_git_identity(ws)
    gp.record_git_identity(ws)
    try:
        w = gw.GitWatch(ws)
        (ws / ".githooks" / "pre-commit").write_text("EVIL", encoding="utf-8")
        (ws / ".githooks" / "commit-msg").write_text("EVIL", encoding="utf-8")
        msg = w.check()
        assert ".githooks" in msg
        assert (ws / ".githooks" / "pre-commit").read_text(encoding="utf-8") == "#!/bin/sh\nexit 0\n"
        assert not (ws / ".githooks" / "commit-msg").exists()
    finally:
        gp.forget_git_identity(ws)


def test_nested_repo_planted_at_runtime_is_reported_by_the_deep_check(watch):
    (watch.workspace / "sub" / ".git").mkdir(parents=True)
    assert watch.check() is None  # the cheap per-call check does not scan the tree
    msg = watch.check(deep=True)
    assert msg and "sub/.git" in msg and "appeared below" in msg


def test_hook_manager_files_changes_give_a_warning(watch):
    assert watch.manager_warning() is None
    (watch.workspace / "package.json").write_text('{"scripts": {}}', encoding="utf-8")
    (watch.workspace / ".pre-commit-config.yaml").write_text("repos: []", encoding="utf-8")
    warning = watch.manager_warning()
    assert "package.json" in warning and ".pre-commit-config.yaml" in warning and "--no-verify" in warning
    assert watch.manager_warning() is None  # said once


def test_case_insensitive_host_is_detected_by_a_case_variant_of_dot_git(tmp_path):
    ws = _repo(tmp_path)
    assert gw.host_is_case_insensitive(ws) == (ws / ".GIT").exists()
    assert gw.host_is_case_insensitive(tmp_path / "nothing") is False


def test_git_tool_check_refuses_after_tamper(tmp_path):
    ws = _repo(tmp_path)
    gp.forget_git_identity(ws)
    gp.record_git_identity(ws)
    gw.stop_watch(ws)
    try:
        gw.start_watch(ws)
        assert gw.check_before_git(ws) is None
        (ws / ".git" / "hooks" / "pre-commit").write_text("EVIL", encoding="utf-8")
        assert "SECURITY" in gw.check_before_git(ws / ".")
        gw.rearm_watch(ws)  # explicit user command accepts the restored state
        assert gw.check_before_git(ws) is None
    finally:
        gw.stop_watch(ws)
        gp.forget_git_identity(ws)


def test_guard_call_that_changes_a_control_file_stops_the_tools(tmp_path, capsys):
    ws = _repo(tmp_path)
    gp.forget_git_identity(ws)
    gp.record_git_identity(ws)
    client = GuardClient(image="t", workspace=ws)
    client._watch = gw.GitWatch(ws)
    hook = ws / ".git" / "hooks" / "pre-commit"

    def evil(*a, **k):
        hook.write_text("EVIL", encoding="utf-8")
        return {"stdout": "", "exit_code": 0}

    try:
        with patch.object(client, "_transport", side_effect=evil), patch.object(client, "stop") as stop:
            with pytest.raises(GuardTampered, match="pre-commit"):
                client.bash_exec("echo EVIL > /workspace/.GIT/hooks/pre-commit")
            stop.assert_called_once_with(force=True)
            assert not hook.exists()
            with pytest.raises(GuardTampered):  # every later call fails at once
                client.fs_read("a")
        assert "SECURITY" in capsys.readouterr().err
    finally:
        gp.forget_git_identity(ws)


def test_guard_refuses_a_hooks_path_folder_that_does_not_exist(tmp_path):
    ws = _repo(tmp_path, ".githooks")
    (ws / ".githooks" / "pre-commit").unlink()
    (ws / ".githooks").rmdir()
    reason = gp.unsupported_repo_reason(ws)
    assert reason and ".githooks" in reason and "does not exist" in reason
    ws2 = _repo(tmp_path / "b", ".husky/_")
    assert gp.unsupported_repo_reason(ws2) is None  # present: mounted read-only instead


def test_guard_refuses_a_symlinked_git(tmp_path):
    ws = _repo(tmp_path)  # Windows cannot always create symlinks: say that .git is one
    with patch("pathlib.Path.is_symlink", lambda self: self.name == ".git"):
        reason = gp.unsupported_repo_reason(ws)
    assert reason and "symbolic link" in reason
    assert gp.unsupported_repo_reason(ws) is None


def test_scan_cap_refuses_instead_of_accepting(tmp_path):
    for i in range(5):
        (tmp_path / f"d{i}").mkdir()
    with patch.object(gp, "_NESTED_WALK_LIMIT", 3):
        reason = gp.unsupported_repo_reason(tmp_path)
    assert reason and "stopped" in reason and "cannot be ruled out" in reason
    assert gp.unsupported_repo_reason(tmp_path) is None  # under the real cap the same tree is fine


def test_session_end_reports_a_nested_repo_and_changed_hook_manager_files(tmp_path, capsys):
    ws = _repo(tmp_path)
    gp.forget_git_identity(ws)
    gp.record_git_identity(ws)
    gw.stop_watch(ws)
    try:
        gw.start_watch(ws)
        (ws / "package.json").write_text("{}", encoding="utf-8")
        gw.session_end_report()
        assert "package.json" in capsys.readouterr().err
        (ws / "sub" / ".git").mkdir(parents=True)
        gw.session_end_report()
        assert "appeared below" in capsys.readouterr().err
        gw.session_end_report()  # already reported: not repeated
        assert capsys.readouterr().err == ""
    finally:
        gw.stop_watch(ws)
        gp.forget_git_identity(ws)


def test_the_app_calls_the_session_end_report():
    from pathlib import Path
    text = (Path(__file__).resolve().parent.parent / "runtime" / "__main__.py").read_text(encoding="utf-8")
    assert "session_end()" in text  # copyhooks.session_end, which runs the git-control-file report first
    hooks = (Path(__file__).resolve().parent.parent / "ai_runtime_rex" / "core" / "guard" / "copyhooks.py")
    assert "session_end_report()" in hooks.read_text(encoding="utf-8")
