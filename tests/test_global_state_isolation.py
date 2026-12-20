# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Cleanup step 7: no mutable state shared between agents in one process, and a resettable config singleton."""

from __future__ import annotations

import io
from contextlib import redirect_stderr


from ai_runtime_rex.core.agent.loop import AgentLoop
from ai_runtime_rex.core.config import Config, get_config
from ai_runtime_rex.core.config import config as config_module
from ai_runtime_rex.core.config.config import reset_config

BASE = {"liteLLM": {"base_url": "http://x", "api_key": "k", "model": "m"}}


class _Session:
    session_id = "s"

    def __getattr__(self, name):
        return lambda *a, **k: None


def _loop(instructions_file=None):
    data = dict(BASE)
    if instructions_file is not None:
        data["instructions"] = {"file": str(instructions_file)}
    with redirect_stderr(io.StringIO()):
        return AgentLoop(Config(data), llm_client=object(), session_manager=_Session(),
                         tool_names=["fileops", "edit"], install_signal_handler=False)


def test_two_loops_keep_their_own_instructions(tmp_path):
    fa, fb = tmp_path / "a.md", tmp_path / "b.md"
    fa.write_text("ALPHA-RULES", encoding="utf-8")
    fb.write_text("BETA-RULES", encoding="utf-8")
    a, b = _loop(fa), _loop(fb)
    assert a._instructions is not b._instructions
    assert "ALPHA-RULES" in a._instructions.user and "BETA-RULES" not in a._instructions.user
    assert "BETA-RULES" in b._instructions.user and "ALPHA-RULES" not in b._instructions.user
    assert a.instruction_paths == [str(fa)] and b.instruction_paths == [str(fb)]
    assert a.instruction_paths is not b.instruction_paths


def test_class_holds_no_shared_instruction_state(tmp_path):
    assert "_instructions" not in vars(AgentLoop) and "instruction_paths" not in vars(AgentLoop)
    f = tmp_path / "a.md"
    f.write_text("X", encoding="utf-8")
    _loop(f)
    fresh = _loop()
    assert fresh._instructions.user == "" and fresh.instruction_paths == []


def test_two_loops_do_not_share_read_state(tmp_path):
    target = tmp_path / "f.txt"
    target.write_text("one\n", encoding="utf-8")
    a, b = _loop(), _loop()
    # a read recorded by A must not unlock an edit by B
    ra = a.read_tracker
    ra.record("k", "digest")
    assert ra.get("k") == "digest" and b.read_tracker.get("k") is None
    assert a.tools["edit"]._tracker is ra and b.tools["edit"]._tracker is b.read_tracker


def test_config_singleton_is_resettable_and_isolated_between_tests():
    first = get_config()
    assert get_config() is first
    reset_config()
    assert config_module._config is None
    second = get_config()
    assert second is not first


def test_config_singleton_starts_empty_in_each_test_1():
    assert config_module._config is None  # the conftest fixture resets it around every test
    get_config()


def test_config_singleton_starts_empty_in_each_test_2():
    assert config_module._config is None
    get_config()
