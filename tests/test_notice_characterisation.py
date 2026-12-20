# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Characterisation of the engine's stderr notes (TUI plan E3, written before the change): the text the REPL and
the one-shot print today for the loop notes (``AgentLoop._note``, compaction, interrupt), the instruction notices
and ``gate.attach_allow_buffer``'s warnings. E3 routes them to ``LoopOptions.on_notice`` when one is set; without
one this output must stay exactly the same."""
import io
import sys

import pytest

import runtime.__main__ as cli
from ai_runtime_rex.core.agent import create_agent_loop
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.llm.client import ChatMessage
from ai_runtime_rex.runtime.embed import GatewayLLM

BAD_SIZE = "ai-rex: allow buffer off: allow buffer size must be a whole number 0..1000000, not 'lots'\n"
UNTRUSTED = (" not loaded: the workspace is not trusted (set workspace.trust: true or AI_REX_WORKSPACE__TRUST=true "
             "to load it)")


class _NullSessions:
    session_id = "char"
    checkpoint_manager = None

    def append(self, entry_type, data):
        return None


def _chunks(text, finish="stop"):
    return [{"choices": [{"index": 0, "delta": {"content": text}}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]}]


class Script:
    def __init__(self, *replies):
        self.replies = list(replies)

    def __call__(self, body):
        return iter(self.replies.pop(0))


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(tmp_path / "home"))
    monkeypatch.delenv("AI_REX_ALLOW_BUFFER", raising=False)


def _loop(script, data=None, **kw):
    cfg = Config({"liteLLM": {"model": "fake"}, "cli": {"unsafe_local_tools": True}, **(data or {})})
    return create_agent_loop(cfg, llm_client=GatewayLLM(script, "fake", context_window=100000), tool_names=[],
                             session_manager=_NullSessions(), install_signal_handler=False, **kw)


def test_truncation_note_on_stderr(capsys):
    loop = _loop(Script(_chunks("half", "length"), _chunks(" rest")))
    capsys.readouterr()
    assert loop.run("q") == "half rest"
    assert capsys.readouterr().err == (
        "ai-rex: response truncated at the output token limit; asking the model to continue\n")


def test_compaction_note_on_stderr(capsys):
    loop = _loop(Script(_chunks("ok")), {"agent": {"context_window": 2000}})
    loop.state.messages = [ChatMessage(role="user", content="old " * 4000),
                           ChatMessage(role="assistant", content="old reply " * 500)]
    capsys.readouterr()
    loop.run("new question")
    err = capsys.readouterr().err
    assert err.startswith("[Context compacted: ") and err.endswith(", threshold 1800]\n")
    assert err.count("\n") == 1


def test_interrupt_note_on_stderr_and_cancel_is_silent(capsys):
    loop = _loop(Script())
    capsys.readouterr()
    loop.interrupt()
    assert capsys.readouterr().err == "\n[Interrupted]\n"
    loop2 = _loop(Script())
    capsys.readouterr()
    loop2.cancel()
    assert capsys.readouterr().err == ""


def test_quiet_loop_prints_none_of_the_loop_notes(capsys):
    loop = _loop(Script(_chunks("half", "length"), _chunks(" rest")), quiet=True)
    loop.run("q")
    loop.interrupt()
    assert capsys.readouterr().err == ""


def test_untrusted_agents_md_notice_on_stderr(tmp_path, capsys):
    (tmp_path / "AGENTS.md").write_text("be nice", encoding="utf-8")
    _loop(Script())
    assert capsys.readouterr().err == f"NOTE: {tmp_path / 'AGENTS.md'}{UNTRUSTED}\n"


def test_allow_buffer_bad_size_on_stderr(capsys):
    _loop(Script(), {"permissions": {"allow_buffer_size": "lots"}})
    assert capsys.readouterr().err == BAD_SIZE


def test_allow_buffer_bad_size_printed_even_by_a_quiet_loop(capsys):
    """Today's quirk (fixed by E3 for ``api.Agent``): ``quiet`` does not reach the gate's allow-buffer warning."""
    _loop(Script(), {"permissions": {"allow_buffer_size": "lots"}}, quiet=True)
    assert capsys.readouterr().err == BAD_SIZE


def test_allow_buffer_corrupt_file_warning_on_stderr(tmp_path, capsys):
    loop = _loop(Script(), {"permissions": {"allow_buffer_size": 10}})
    path = loop.gate.rules.buffer.path
    capsys.readouterr()
    from ai_runtime_rex.core.permissions import allow_buffer
    allow_buffer._REGISTRY.pop(str(path), None)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    try:
        _loop(Script(), {"permissions": {"allow_buffer_size": 10}})
    finally:
        allow_buffer._REGISTRY.pop(str(path), None)
    err = capsys.readouterr().err
    assert err.startswith("ai-rex: allow buffer: ") and " is corrupt (" in err and err.count("\n") == 1


def test_one_shot_prints_the_notes_on_stderr(tmp_path, monkeypatch):
    """The one-shot path end to end: the untrusted AGENTS.md notice and the truncation note reach stderr."""
    (tmp_path / "AGENTS.md").write_text("be nice", encoding="utf-8")
    script = Script(_chunks("half", "length"), _chunks(" rest"))
    monkeypatch.setattr("ai_runtime_rex.runtime.providers.make_llm",
                        lambda config: GatewayLLM(script, "fake", context_window=100000))
    monkeypatch.setattr(cli, "_REPL_LOOP", None)
    monkeypatch.setattr(cli, "migrate_legacy_config", lambda: None)
    monkeypatch.setattr(cli, "set_quiet", lambda quiet: None)
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    monkeypatch.setattr(sys, "argv", ["ai-rex", "--no-tools", "-i", "q"])
    try:
        cli.main()
    except SystemExit:
        pass
    lines = err.getvalue().splitlines()
    assert f"NOTE: {tmp_path / 'AGENTS.md'}{UNTRUSTED}" in lines
    assert "ai-rex: response truncated at the output token limit; asking the model to continue" in lines
    assert "half rest" in out.getvalue()
