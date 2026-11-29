# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""TUI plan E4: ``api.Agent.set_model(name)`` and ``api.Agent.context_usage()`` on a fake LLM. The switch is the
same engine function as the JSONL bridge's ``model`` command (``context_status.switch_model``)."""
import pytest

from ai_runtime_rex.api import Agent
from ai_runtime_rex.core.agent.context_status import switch_model
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.runtime.embed import GatewayLLM

KEYS = {"used", "limit", "percent", "model", "source"}


class Script:
    """Fake chat callable: answers 'ok' and records the model of every request."""

    def __init__(self):
        self.models = []

    def __call__(self, body):
        self.models.append(body["model"])
        return iter([{"choices": [{"index": 0, "delta": {"content": "ok"}}]},
                     {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}])


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(tmp_path / "home"))


def _agent(script, window=None):
    return Agent(model="fake", llm_client=GatewayLLM(script, "fake", context_window=window),
                 config_overrides={"cli.unsafe_local_tools": True})


def test_set_model_changes_the_model_of_the_next_request():
    script = Script()
    agent = _agent(script)
    agent.run("one")
    agent.set_model("claude-sonnet-4-0")
    agent.run("two")
    assert script.models == ["fake", "claude-sonnet-4-0"]
    assert agent.model == "claude-sonnet-4-0"


def test_set_model_returns_the_status_against_the_new_window():
    agent = _agent(Script())
    status = agent.set_model("claude-sonnet-4-0")
    assert set(status) == KEYS
    assert status["model"] == "claude-sonnet-4-0" and status["limit"] == 200000
    assert status == agent.context_usage()


def test_context_usage_matches_the_context_event():
    agent = _agent(Script(), window=50000)
    events = list(agent.stream("hello", events=True))
    event = events[-1]
    assert event.kind == "context"
    usage = agent.context_usage()
    assert set(usage) == KEYS
    assert usage == {k: event.data[k] for k in KEYS}
    assert usage["limit"] == 50000 and usage["model"] == "fake" and usage["used"] > 0


def test_context_usage_has_no_side_effects():
    seen = []
    agent = _agent(Script())
    agent._session._user_on_context = seen.append
    agent.context_usage()
    assert seen == []


def test_empty_name_raises_and_changes_nothing():
    script = Script()
    agent = _agent(script)
    with pytest.raises(ValueError, match="empty model name"):
        agent.set_model("")
    agent.run("x")
    assert agent.model == "fake" and script.models == ["fake"]


def test_failed_estimate_still_switches_and_raises(monkeypatch):
    script = Script()
    agent = _agent(script)

    def boom():
        raise RuntimeError("no table")
    monkeypatch.setattr(agent._session.loop, "report_context", boom)
    with pytest.raises(RuntimeError, match="context estimate failed: no table"):
        agent.set_model("other")
    agent.run("x")
    assert script.models == ["other"]


def test_switch_model_on_a_bare_object():
    cfg = Config({"liteLLM": {"model": "a"}})
    assert switch_model(object(), cfg, "b") == {"model": "b", "context": None, "error": None}
    assert cfg.get("liteLLM.model") == "b"
