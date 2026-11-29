# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""TUI plan E5: ``api.Agent.status()``, a plain dict for the status line and the doctor, on a fake LLM with a
temporary install folder (its recorded shell). It never contains a key."""
import json
import os

import pytest

from ai_runtime_rex.api import Agent
from ai_runtime_rex.runtime.embed import GatewayLLM

SENTINEL = "sk-SENTINEL-e5-7f3a9c"


def _fake_llm():
    return GatewayLLM(lambda body: iter(()), "fake", context_window=1000)


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(tmp_path / "home"))
    monkeypatch.delenv("AI_REX_ALLOW_BUFFER", raising=False)


@pytest.fixture
def install(tmp_path):
    """A temporary install folder with a recorded bash executable."""
    folder = tmp_path / "install"
    folder.mkdir()
    shell = folder / ("bash.exe" if os.name == "nt" else "bash")
    shell.write_text("", encoding="utf-8")
    shell.chmod(0o755)
    return shell


def _agent(**overrides):
    return Agent(model="fake", base_url="http://127.0.0.1:4555/v1", llm_client=_fake_llm(),
                 config_overrides=overrides)


def test_status_fields(install):
    agent = _agent(**{"tools.shell": "bash", "tools.shell_path": str(install), "permissions.allow_buffer_size": 7,
                      "agent.max_steps": 9, "cli.unsafe_local_tools": True})
    assert agent.status() == {
        "model": "fake",
        "base_url": "http://127.0.0.1:4555/v1",
        "tools_mode": "local",
        "shell": {"name": "bash", "path": str(install)},
        "allow_buffer": {"entries": 0, "size": 7},
        "max_steps": 9,
    }


def test_defaults_guard_mode_no_buffer(install):
    status = _agent(**{"tools.shell": "bash", "tools.shell_path": str(install)}).status()
    assert status["tools_mode"] == "guard" and status["allow_buffer"] is None and status["max_steps"] == 60
    json.dumps(status)  # plain data only


def test_buffer_entries_are_counted(install, tmp_path):
    agent = _agent(**{"permissions.allow_buffer_size": 5})
    agent._session.loop.gate.rules.buffer.add("write", "notes.txt")
    assert agent.status()["allow_buffer"] == {"entries": 1, "size": 5}


def test_status_follows_set_model():
    agent = _agent()
    agent.set_model("other")
    assert agent.status()["model"] == "other"


def test_no_key_anywhere_in_status(monkeypatch, install):
    for var in ("AI_REX_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(var, SENTINEL)
    agent = Agent(model="fake", api_key=SENTINEL, base_url=f"http://user:{SENTINEL}@gw.test:4000/v1?key={SENTINEL}",
                  llm_client=_fake_llm(), config_overrides={"tools.shell": "bash", "tools.shell_path": str(install)})
    status = agent.status()
    assert SENTINEL not in json.dumps(status) and SENTINEL not in repr(status)
    assert status["base_url"].startswith("http://") and status["base_url"].endswith("@gw.test:4000/v1")


@pytest.mark.parametrize("url, shown", [
    (f"u:{SENTINEL}@h:4000", "***@h:4000"),
    (f"//u:{SENTINEL}@h/x", "//***@h/x"),
    ("https://[bad", "<invalid url>"),
    (f"https://gw.test/v1?key={SENTINEL}#{SENTINEL}", "https://gw.test/v1"),
    (f"http://a@b:{SENTINEL}@gw.test/v1", "http://***@gw.test/v1"),
])
def test_base_url_without_scheme_or_unparsable_never_leaks(url, shown):
    from ai_runtime_rex.runtime.embed import _public_url
    assert _public_url(url) == shown


def test_no_key_in_status_for_a_schemeless_base_url(monkeypatch, install):
    agent = _agent(**{"tools.shell": "bash", "tools.shell_path": str(install)})
    agent._session._cfg.set("liteLLM.base_url", f"u:{SENTINEL}@h:4000")
    status = agent.status()
    assert SENTINEL not in json.dumps(status) and status["base_url"] == "***@h:4000"
