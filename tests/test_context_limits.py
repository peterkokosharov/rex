#!/usr/bin/env python3

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Honest per-model context limits: current Claude windows, guessed default with a warning, capped threshold."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

from ai_runtime_rex.core.agent import compact_threshold, create_agent_loop, resolve_context_window
from ai_runtime_rex.core.agent.context import resolve_context_window_info
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.session import SessionManager


class _LLM:
    def __init__(self, model):
        self.default_model = model


def _loop(model, **extra):
    data = {"liteLLM": {"base_url": "http://dummy:4000", "api_key": "dummy", "model": model}}
    data.update(extra)
    session = MagicMock(spec=SessionManager)
    session.session_id = "s"
    return create_agent_loop(Config(data), llm_client=_LLM(model), session_manager=session, tools=[])


def test_current_claude_windows():
    for name in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2"):
        assert resolve_context_window_info(name, Config({})) == (200_000, "table")
    for name in ("claude-opus-5-5[1m]", "claude-sonnet-5-5[1m]", "claude-fable-5-2[1m]"):
        assert resolve_context_window_info(name, Config({})) == (1_000_000, "table")


def test_unknown_model_is_200k_default_one_notice_per_model_and_loop(caplog):
    loop = _loop("mystery-model")
    assert loop.context_window_info() == (200_000, "default")
    with caplog.at_level(logging.INFO):
        preview = loop.context_status()  # previews and polling never consume the notice
        poll = loop.context_status()
        first = loop.report_context()
        second = loop.report_context()
    assert preview["guessed"] and preview["limit"] == 200_000 and "notice" not in preview and "notice" not in poll
    assert first["guessed"] and "mystery-model" in first["notice"] and "200k" in first["notice"]
    assert second["guessed"] and "notice" not in second  # once per model and loop
    records = [r for r in caplog.records if "mystery-model" in r.getMessage()]
    assert len(records) == 1 and records[0].levelno == logging.INFO  # not a WARNING: no second message on stderr


def test_notice_uses_the_hosts_where_text():
    loop = _loop("mystery-model")
    loop.context_how = "set context_window in [backend.x] of /c.conf"
    assert "[backend.x] of /c.conf" in loop.report_context()["notice"]


def test_known_model_has_no_guess_flag():
    status = _loop("claude-opus-5-5").context_status()
    assert status["source"] == "table" and "guessed" not in status and "notice" not in status


def test_threshold_is_capped_for_1m_models():
    assert compact_threshold(resolve_context_window("claude-opus-5-5[1m]", Config({}))) == 400_000
    assert _loop("claude-opus-5-5[1m]").compact_threshold() == 400_000


def test_threshold_below_cap_is_ratio_of_window():
    assert compact_threshold(200_000) == 180_000
    assert _loop("claude-sonnet-5-5").compact_threshold() == 180_000
    assert _loop("mystery-model").compact_threshold() == 180_000  # unknown: 0.9 * guessed 200k


def test_cap_is_configurable_and_junk_falls_back():
    assert _loop("claude-opus-5-5[1m]", cli={"compact_max_tokens": 900_000}).compact_threshold() == 900_000
    assert _loop("claude-opus-5-5", cli={"compact_max_tokens": 100_000}).compact_threshold() == 100_000
    assert _loop("claude-opus-5-5[1m]", cli={"compact_max_tokens": "junk"}).compact_threshold() == 400_000


def test_repl_prints_the_notice_once_and_quiet_suppresses_it(capsys):
    from runtime import repl_helpers
    status = {"model": "m", "source": "default", "limit": 200_000, "percent": 1, "notice": "ONE NOTICE"}
    repl_helpers._on_context(status)
    assert capsys.readouterr().err.count("ONE NOTICE") == 1
    repl_helpers._on_context(dict(status), quiet=True)
    assert capsys.readouterr().err == ""
    repl_helpers._on_context({"model": "m", "source": "default", "limit": 200_000, "percent": 1})
    assert capsys.readouterr().err == ""  # no notice in the status: nothing to print
