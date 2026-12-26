# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-6
"""A ``docker_guard.read_only`` list that would protect nothing is refused, never accepted in silence (0.5.5)."""

from __future__ import annotations

import pytest

from ai_runtime_rex.core.config import Config

from rex_tools.guard import sync as syncmod
from rex_tools.guard.copyin import CopySettings
from rex_tools.guard.copyvol import CopyError
from rex_tools.guard.sync import CopySession


@pytest.fixture
def prepare(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    (ws / "Core/hooks").mkdir(parents=True)
    (ws / "Core/hooks/x.py").write_text("x\n")
    (ws / "[id].js").write_text("x\n")
    made = []
    for name in ("sweep_stale", "prune_sessions", "fill_volume", "remove_volume"):
        monkeypatch.setattr(syncmod, name, lambda *a, **k: None)
    monkeypatch.setattr(syncmod, "create_volume", lambda engine, name: made.append(name))

    def run(section):
        CopySession("eng", ws, CopySettings.from_config(section), tmp_path / "state").prepare("image")
        return made

    run.made = made
    return run


@pytest.mark.parametrize("section", [
    {"read_only": ["core/hooks/**"]}, {"read_only": ["*.mk"]}, {"read_only": ["core/hoks"]},
    {"read_only": ["core", "missing"]}, {"read_only": ["core"], "read_only_except": ["core/hooks/*.py"]},
])
def test_an_entry_that_protects_nothing_refuses_the_start(prepare, section):
    with pytest.raises(CopyError, match="read_only"):
        prepare(section)
    assert prepare.made == []


@pytest.mark.parametrize("section", [
    {}, {"read_only": ["core/HOOKS"]}, {"read_only": ["[id].js"]},
    {"read_only": ["core"], "read_only_except": ["core/hooks/not-there-yet.py"]},
])
def test_existing_paths_in_any_letter_case_are_accepted(prepare, section):
    assert prepare(section)


@pytest.mark.parametrize("asks", [{}, {"docker_guard": {}}, {"docker_guard": {"read_only": []}}])
def test_a_caller_without_a_network_key_is_not_given_the_running_network(asks):
    """No ``network`` key means "none": a guard that has a network is weaker than that caller asks for (0.5.5)."""
    from rex_tools.guard import GuardClient

    open_guard = GuardClient.from_config(Config({"docker_guard": {"network_mode": "bridge"}}))
    with pytest.raises(RuntimeError, match="network"):
        open_guard.refuse_weaker(Config(asks))
    open_guard.refuse_weaker(Config({"docker_guard": {"network_mode": "bridge"}}))
    GuardClient.from_config(Config({})).refuse_weaker(Config(asks))
