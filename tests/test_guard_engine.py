# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""docker_guard.engine (docker / podman / full path) and docker_guard.network; fakes only, no container."""

from __future__ import annotations

import json
import subprocess
from unittest.mock import MagicMock, patch

import pytest

from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.guard import GuardClient, engine


@pytest.fixture(autouse=True)
def _fresh_machine_cache():
    engine._machine_checked.clear()
    yield
    engine._machine_checked.clear()


def _cmd(engine_=None, **kw):
    c = GuardClient(image="x:1", workspace="/tmp/w", **kw)
    c.engine = engine_ or c.engine
    with patch("ai_runtime_rex.core.guard.git_protect_mounts", return_value=[]):
        return c._command()


def test_default_engine_is_docker_and_network_none():
    cmd = _cmd()
    assert cmd[:2] == ["docker", "run"] and cmd[cmd.index("--network") + 1] == "none"


def test_engine_name_and_full_path():
    path = "C:/Users/x/Podman/podman.exe"
    assert _cmd(path)[0] == path
    assert [engine.engine_name(e) for e in ("docker", "podman", path, r"C:\a\Docker.EXE")] == \
        ["docker", "podman", "podman", "docker"]


def test_network_true_omits_the_network_flag_false_keeps_it():
    assert "--network" not in _cmd(network_mode="")  # what from_config passes for docker_guard.network: true
    assert "--network" in _cmd()
    assert _cmd(network_mode="bridge")[_cmd(network_mode="bridge").index("--network") + 1] == "bridge"


def test_from_config_reads_engine_and_network():
    cfg = MagicMock()
    cfg.get.side_effect = lambda k, d=None: {"docker_guard": {"engine": "podman", "network": True}}.get(k, d)
    c = GuardClient.from_config(cfg)
    assert (c.engine, c.network_mode) == ("podman", "")
    cfg.get.side_effect = lambda k, d=None: d
    c = GuardClient.from_config(cfg)
    assert (c.engine, c.network_mode) == ("docker", "none")
    cfg.get.side_effect = lambda k, d=None: {"docker_guard": {"network": True, "network_mode": "bridge"}}.get(k, d)
    assert GuardClient.from_config(cfg).network_mode == ""  # network true wins over network_mode


def test_resolve_image_and_rm_use_the_engine():
    c = GuardClient(workspace="/tmp/w")
    c.engine = "podman"
    with patch("subprocess.run", return_value=MagicMock(returncode=0)) as run:
        assert c._resolve_image() == "ai-rex-guard:latest"
        c._docker_rm("n1")
    assert [call.args[0][:2] for call in run.call_args_list] == [["podman", "image"], ["podman", "rm"]]


def _runner(machines, start_rc=0):
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        if argv[1:3] == ["machine", "list"]:
            return subprocess.CompletedProcess(argv, 0, json.dumps(machines), "")
        return subprocess.CompletedProcess(argv, start_rc, "", "boom")
    return run, calls


def test_stopped_podman_machine_is_started_once(capsys):
    run, calls = _runner([{"Name": "m", "Running": False}])
    with patch("subprocess.run", run):
        engine.ensure_engine_ready("podman")
        engine.ensure_engine_ready("podman")
    assert [c[1:3] for c in calls] == [["machine", "list"], ["machine", "start"]]
    assert "podman machine is stopped" in capsys.readouterr().err


def test_running_or_missing_machine_and_docker_start_nothing():
    run, calls = _runner([{"Running": True}])
    with patch("subprocess.run", run):
        engine.ensure_engine_ready("podman")
    run2, calls2 = _runner([])
    with patch("subprocess.run", run2):
        engine.ensure_engine_ready("/x/podman")
        engine.ensure_engine_ready("docker")
    assert [c[1:3] for c in calls] == [["machine", "list"]] and [c[1:3] for c in calls2] == [["machine", "list"]]


def test_failed_machine_start_is_a_clear_error():
    run, _ = _runner([{"Running": False}], start_rc=125)
    with patch("subprocess.run", run), pytest.raises(RuntimeError, match="podman machine start. failed: boom"):
        engine.ensure_engine_ready("podman")


def test_start_runs_ensure_ready_for_the_configured_engine(tmp_path):
    (tmp_path / ".git").mkdir()
    c = GuardClient(image="x:1", workspace=tmp_path)
    c.engine = "podman"
    proc = MagicMock()
    proc.poll.return_value = None
    with patch("subprocess.Popen", return_value=proc) as popen, \
            patch("ai_runtime_rex.core.guard.ensure_engine_ready") as ready, \
            patch("ai_runtime_rex.core.guard.unsupported_repo_reason", return_value=""), \
            patch("ai_runtime_rex.core.guard.record_git_identity"), \
            patch.object(GuardClient, "_wait_ready"), patch.object(GuardClient, "_resolve_image", return_value="x:1"):
        c.start()
    ready.assert_called_once_with("podman")
    assert popen.call_args.args[0][0] == "podman"


def test_hints_name_the_configured_engine():
    from ai_runtime_rex.core.guard import configured_name
    with patch("ai_runtime_rex.core.guard.engine.configured_engine", return_value="C:/p/podman.exe"):
        assert configured_name() == "podman"


@pytest.mark.parametrize("value,empty", [(True, True), ("true", True), ("YES", True), ("on", True), (1, True),
                                          (False, False), ("no", False), ("off", False), ("false", False),
                                          ("0", False), (0, False), (None, False), ("", False)])
def test_network_setting_is_parsed_strictly(value, empty):
    """``AI_REX_DOCKER_GUARD__NETWORK=no`` must not give the container default networking (audit 2026-11-30)."""
    client = GuardClient.from_config(Config({"docker_guard": {"network": value}}))
    assert (client.network_mode == "") is empty


def test_network_setting_with_an_unknown_string_is_a_config_error():
    with pytest.raises(ValueError, match="docker_guard.network.*not a boolean"):
        GuardClient.from_config(Config({"docker_guard": {"network": "maybe"}}))


def test_schema_names_are_the_names_the_guard_client_reads():
    """The documented ``memory`` / ``cpus`` must have an effect (audit 2026-11-30: schema said memory_limit)."""
    from ai_runtime_rex.core.config.schema import DEFAULT_SCHEMA
    names = set(DEFAULT_SCHEMA.nested["docker_guard"].fields)
    assert {"memory", "cpus", "pids_limit", "engine", "network", "image"} <= names
    assert not names & {"memory_limit", "cpu_limit"}
    client = GuardClient.from_config(Config({"docker_guard": {"memory": "1G", "cpus": 1.5, "mode": "mount"}}))
    assert (client.memory, client.cpus) == ("1G", "1.5")
    cmd = client._command()
    assert cmd[cmd.index("--memory") + 1] == "1G" and cmd[cmd.index("--cpus") + 1] == "1.5"
