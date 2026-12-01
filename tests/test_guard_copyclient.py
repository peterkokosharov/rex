# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""GuardClient in copy mode: the run command (no host mount), the start sequence, the config keys, the git tool
on the host after a sync, and the terminal approver."""

from __future__ import annotations

import io
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from ai_runtime_rex.core.config.guardfields import DOCKER_GUARD_FIELDS
from ai_runtime_rex.core.guard import GuardClient, copyclient
from ai_runtime_rex.core.guard.copyin import CopySettings


class FakeSession:
    instances: list = []

    def __init__(self, engine, workspace, settings, state_dir):
        self.engine, self.workspace, self.settings, self.state_dir = engine, workspace, settings, state_dir
        self.volume = "rex-copy-7-1"
        self.files_copied, self.bytes_copied, self.copy_seconds = 3, 30, 0.1
        self.prepared_with = None
        FakeSession.instances.append(self)

    def prepare(self, image):
        self.prepared_with = image


def _copy_client(tmp_path):
    client = GuardClient(image="test:latest", workspace=tmp_path)
    client.copy = CopySettings()
    return client


def _mounts(cmd):
    return [cmd[i + 1] for i, a in enumerate(cmd) if a == "-v"]


def test_a_plain_client_is_legacy_mount_mode(tmp_path):
    client = GuardClient(image="test:latest", workspace=tmp_path)
    assert client.copy is None and client.copy_session is None
    assert f"{tmp_path}:/workspace:rw" in _mounts(client._command())


def test_copy_command_mounts_only_the_volume_and_sets_the_switch(tmp_path, monkeypatch):
    monkeypatch.setattr(copyclient, "CopySession", FakeSession)
    client = _copy_client(tmp_path)
    with patch.object(GuardClient, "_resolve_image", return_value="test:latest"):
        client._prepare_copy()
    cmd = client._command()
    assert _mounts(cmd) == ["rex-copy-7-1:/workspace:rw"]
    assert "GUARD_COPY=1" in cmd and str(tmp_path) not in " ".join(cmd)
    assert "--read-only" in cmd and "--cap-drop" in cmd and cmd[cmd.index("--user") + 1] == "1000:1000"
    assert "/workspace/.git" not in " ".join(cmd)


def test_prepare_runs_once_per_session_with_the_resolved_image(tmp_path, monkeypatch, capsys):
    FakeSession.instances.clear()
    monkeypatch.setattr(copyclient, "CopySession", FakeSession)
    client = _copy_client(tmp_path)
    with patch.object(GuardClient, "_resolve_image", return_value="resolved:1"):
        client._prepare_copy()
        client._prepare_copy()  # a guard restart: the volume is kept, no second copy
    assert len(FakeSession.instances) == 1 and FakeSession.instances[0].prepared_with == "resolved:1"
    assert client.copy_session is FakeSession.instances[0]
    assert "3 files" in capsys.readouterr().err


def test_copy_command_without_a_volume_is_an_error(tmp_path):
    with pytest.raises(RuntimeError):
        _copy_client(tmp_path)._copy_run_args()


def test_start_in_copy_mode_prepares_the_volume_and_skips_the_legacy_git_checks(tmp_path, monkeypatch):
    monkeypatch.setattr(copyclient, "CopySession", FakeSession)

    def boom(*a, **k):
        raise AssertionError("legacy mount-mode git protection must not run in copy mode")
    monkeypatch.setattr("ai_runtime_rex.core.guard.unsupported_repo_reason", boom)
    monkeypatch.setattr("ai_runtime_rex.core.guard.record_git_identity", boom)
    client = _copy_client(tmp_path)
    proc = MagicMock()
    proc.poll.return_value = None
    order = []
    with patch("subprocess.Popen", side_effect=lambda *a, **k: order.append("popen") or proc), \
            patch("ai_runtime_rex.core.guard.ensure_engine_ready", side_effect=lambda e: order.append("engine")), \
            patch.object(GuardClient, "_wait_ready"), \
            patch.object(GuardClient, "_resolve_image", return_value="test:latest"):
        client.start()
    assert order == ["engine", "popen"] and client.copy_session.prepared_with == "test:latest"
    assert client._watch is None


def test_a_copy_failure_stops_the_start(tmp_path, monkeypatch):
    class Failing(FakeSession):
        def prepare(self, image):
            raise copyclient_error("too many files")
    from ai_runtime_rex.core.guard.copyvol import CopyError as copyclient_error
    monkeypatch.setattr(copyclient, "CopySession", Failing)
    client = _copy_client(tmp_path)
    with patch("subprocess.Popen") as popen, patch("ai_runtime_rex.core.guard.ensure_engine_ready"), \
            patch.object(GuardClient, "_resolve_image", return_value="x"):
        with pytest.raises(RuntimeError, match="too many files"):
            client.start()
    popen.assert_not_called()


@pytest.mark.parametrize("section,expect_copy", [({}, True), ({"mode": "copy"}, True), ({"mode": "MOUNT"}, False)])
def test_configure_copy_reads_the_mode(tmp_path, section, expect_copy):
    client = GuardClient(image="x", workspace=tmp_path)
    client.configure_copy(section)
    assert (client.copy is not None) is expect_copy


def test_configure_copy_rejects_an_unknown_mode(tmp_path):
    with pytest.raises(ValueError, match="copy or mount"):
        GuardClient(image="x", workspace=tmp_path).configure_copy({"mode": "bind"})


def test_from_config_defaults_to_copy_mode(tmp_path):
    class Cfg:
        def __init__(self, section):
            self.section = section

        def get(self, key, default=None):
            return self.section if key == "docker_guard" else default
    assert GuardClient.from_config(Cfg({})).copy is not None
    assert GuardClient.from_config(Cfg({"mode": "mount"})).copy is None
    client = GuardClient.from_config(Cfg({"copy_max_files": 9, "sync_max_file_bytes": 5}))
    assert client.copy.max_files == 9 and client.copy.sync_max_file_bytes == 5


def test_config_schema_has_every_copy_key_with_the_design_defaults():
    fields = dict(DOCKER_GUARD_FIELDS)
    expected = {"mode": "copy", "copy_max_files": 50000, "copy_max_bytes": 1 << 30, "copy_timeout": 120,
                "sync": "turn", "sync_max_file_bytes": 4 << 20, "sync_max_bytes": 500 << 20, "sync_max_deletes": 50}
    for key, value in expected.items():
        assert fields[key].default == value
    assert fields["mode"].choices == ["copy", "mount"]


# --- the git tool in copy mode ---

class _Cfg:
    def __init__(self, **values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


def test_git_tool_offers_every_operation_in_copy_mode_and_only_reads_in_mount_mode():
    from ai_runtime_rex.core.tools.git import GitTool
    copy_tool = GitTool(_Cfg())
    mount_tool = GitTool(_Cfg(**{"docker_guard.mode": "mount"}))
    assert "commit" in copy_tool.schema.parameters["properties"]["operation"]["enum"]
    assert mount_tool.schema.parameters["properties"]["operation"]["enum"] == ["status", "diff", "log", "branch"]


def test_git_tool_in_copy_mode_syncs_then_runs_on_the_host(tmp_path, monkeypatch):
    from ai_runtime_rex.core.tools import git as gitmod
    calls = []
    monkeypatch.setattr(gitmod, "sync_before_git", lambda: calls.append("sync"))
    monkeypatch.setattr(gitmod, "_run_local_git",
                        lambda op, args, cwd: calls.append(("git", op, args[:2], cwd)) or {"exit_code": 0})
    tool = gitmod.GitTool(_Cfg())
    tool._guard = MagicMock(workspace=tmp_path)
    assert tool.execute(operation="status") == {"exit_code": 0}
    assert calls[0] == "sync" and calls[1][1] == "status" and calls[1][3] == tmp_path.resolve()
    tool.execute(operation="commit", message="m")
    assert calls[-1][1] == "commit"
    tool._guard.git_status.assert_not_called()  # never the container's git


def test_git_tool_in_mount_mode_still_uses_the_guard(monkeypatch):
    from ai_runtime_rex.core.tools import git as gitmod
    tool = gitmod.GitTool(_Cfg(**{"docker_guard.mode": "mount"}))
    tool._guard = MagicMock()
    tool._guard.git_status.return_value = {"exit_code": 0}
    monkeypatch.setattr(gitmod, "sync_before_git", lambda: pytest.fail("no sync in mount mode"))
    tool.execute(operation="status")
    tool._guard.git_status.assert_called_once()


# --- terminal approver ---

def test_approver_is_none_without_a_terminal(monkeypatch):
    from ai_runtime_rex.core.guard import copyprompt as copy_approver
    monkeypatch.setattr(copy_approver, "_isatty", lambda s: False)
    assert copy_approver.terminal_approver() is None


def _approver(monkeypatch, answers):
    from ai_runtime_rex.core.guard import copyprompt as copy_approver
    monkeypatch.setattr(copy_approver, "_isatty", lambda s: True)
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(a + "\n" for a in answers)))
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    return copy_approver.terminal_approver()


def test_approver_only_yes_is_yes(monkeypatch):
    approve = _approver(monkeypatch, ["y", "", "n", "maybe"])
    assert approve("held", "f", "diff") is True
    assert approve("held", "f", "diff") is False
    assert approve("held", "f", "diff") is False
    assert approve("held", "f", "diff") is False


def test_approver_eof_is_no(monkeypatch):
    assert _approver(monkeypatch, [])("held", "f", "") is False


def test_approver_all_covers_the_rest_of_one_sync_but_not_a_bulk_question(monkeypatch):
    approve = _approver(monkeypatch, ["a", "n"])
    assert approve("held", "f1", "") is True
    assert approve("held", "f2", "") is True  # no prompt: "all"
    assert approve("bulk", "big sync", "") is False  # still asked, answered n
    approve.begin()
    assert approve("held", "f3", "") is False  # EOF: "all" was reset


def test_approver_escapes_terminal_control_characters(monkeypatch):
    approve = _approver(monkeypatch, ["n"])
    approve("held", "evil\x1b[2Jname", "diff\x1b[31m")
    assert "\x1b" not in sys.stderr.getvalue()
