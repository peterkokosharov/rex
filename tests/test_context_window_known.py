# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Context windows of the models in use: built-in table, endpoint probe, --context, and the note for an unknown one."""

from __future__ import annotations

import io

import pytest

from ai_runtime_rex.core.agent.context import resolve_context_window_info
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.agent import cli_hints
from runtime import oneshot
from runtime.cli_args import create_parser
from runtime.setup import apply_cli_flags

KNOWN = {
    "nemotron-ultra": 1_000_000,
    "nvidia/nvidia/nemotron-3-ultra-550b-a55b": 1_000_000,
    "nemotron-super": 1_048_576,
    "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b": 1_048_576,
    "nvidia/nvidia/nemotron-3.5-lightning-30b-a3b": 262_144,
    "nvidia/mistralai/mistral-large-4-1t-a52b": 1_000_000,
}


@pytest.mark.parametrize("model,window", KNOWN.items())
def test_known_models_have_their_real_window(model, window):
    assert resolve_context_window_info(model) == (window, "table")


def test_unknown_model_is_default_but_the_endpoint_report_wins():
    assert resolve_context_window_info("some/new-model")[1] == "default"
    assert resolve_context_window_info("some/new-model", endpoint=lambda m: 524_288) == (524_288, "endpoint")
    assert resolve_context_window_info("nemotron-ultra", endpoint=lambda m: 77_000) == (77_000, "endpoint")


def test_context_flag_parses_and_beats_config_and_endpoint():
    args = create_parser().parse_args(["--context", "262144", "-m", "x"])
    assert args.context == 262144
    for bad in ("0", "-5", "abc"):
        with pytest.raises(SystemExit):
            create_parser().parse_args(["--context", bad])
    cfg = Config({"models": {"x": {"context_window": 8000}}, "agent": {"context_window": 9000}})
    cfg.set("cli.context_window", 262144)
    assert resolve_context_window_info("x", cfg, endpoint=lambda m: 5) == (262144, "config")


def test_apply_cli_flags_stores_the_context_flag(monkeypatch):
    import types
    args = create_parser().parse_args(["--context", "300000"])
    loaded = types.SimpleNamespace(config=Config({}), origins={}, selection=None)
    monkeypatch.setattr("runtime.setup.apply_shell_choice", lambda *a, **k: "default")
    monkeypatch.setattr("runtime.setup.ShellSeams", lambda **k: None)
    apply_cli_flags(loaded, args)
    assert loaded.config.get("cli.context_window") == 300000


def test_unknown_model_note_goes_to_stderr_once_with_the_override_hint():
    cli_hints._NOTED.clear()
    err = io.StringIO()
    oneshot.setup_logging(0, None, "text", err)
    for status in ({"model": "foo/bar", "source": "default", "limit": 32000},) * 2 + (
            {"model": "known", "source": "table", "limit": 1000000},):
        cli_hints.context_note(status, oneshot.LOG)
    lines = err.getvalue().strip().splitlines()
    assert len(lines) == 1
    assert "foo/bar" in lines[0] and "32000" in lines[0] and "--context N" in lines[0]


def test_oneshot_prints_the_note_for_an_unknown_model_and_not_with_context_flag():
    from ai_runtime_rex.core.llm.client import ChatCompletionChunk

    class Script:
        default_model = "mystery/model"

        def chat_completion(self, **kw):
            return iter([ChatCompletionChunk(choices=[{"delta": {"content": "ok"}, "finish_reason": "stop"}])])

    for flag, expect in ((None, True), (500_000, False)):
        cli_hints._NOTED.clear()
        cfg = Config({"liteLLM": {"base_url": "http://d:4000", "api_key": "k", "model": "mystery/model"},
                      "cli": {"unsafe_local_tools": True, **({"context_window": flag} if flag else {})}})
        err = io.StringIO()
        code = oneshot.run_oneshot(cfg, oneshot.Options(text="hi", no_tools=True), llm_factory=Script,
                                   stdin=io.StringIO(""), stdout=io.StringIO(), stderr=err)
        assert code == 0
        assert ("mystery/model" in err.getvalue()) is expect
