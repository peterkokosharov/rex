# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""The 2-line start banner of the ai-rex REPL (owner's pick: compact form of
docs/design/2026-11-28-banner-variants.md): text, ASCII fallback, colours, and where it is not printed."""

from __future__ import annotations

import io
import sys

import pytest

import runtime.__main__ as cli
from ai_runtime_rex.core.cli import ansi
from ai_runtime_rex.core.config import Config


class _Out(io.StringIO):
    def __init__(self, tty=True, encoding="utf-8"):
        super().__init__()
        self._tty = tty
        self._encoding = encoding

    @property
    def encoding(self):
        return self._encoding

    def isatty(self):
        return self._tty


@pytest.fixture
def plain(monkeypatch):
    monkeypatch.setattr(ansi, "COLOR", False)
    monkeypatch.delenv("TERM", raising=False)


def test_banner_text(plain):
    assert cli.startup_banner("0.4.2", "sonnet", "kiko", r"C:\private\rex") == (
        "\u259f\u259b rex 0.4.2 \u00b7 sonnet via kiko\n   C:\\private\\rex \u00b7 /help")


def test_banner_ascii_fallback(plain):
    assert cli.startup_banner("0.4.2", "sonnet", "kiko", "/w", ascii_only=True) == (
        ">> rex 0.4.2 . sonnet via kiko\n   /w . /help")


def test_banner_colours_follow_the_theme_roles(monkeypatch):
    monkeypatch.setattr(ansi, "COLOR", True)
    text = cli.startup_banner("1", "m", "b", "/w")
    assert text.startswith("\033[36m\u259f\u259b\033[0m \033[1mrex 1\033[0m")
    assert "\033[90m/w\033[0m" in text and "\033[36m/help\033[0m" in text


def test_no_color_disables_ansi(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("FORCE_COLOR", "1")
    assert ansi.supports_color(_Out()) is False


def test_needs_ascii(monkeypatch):
    monkeypatch.delenv("TERM", raising=False)
    assert cli.needs_ascii(_Out(encoding="utf-8")) is False
    assert cli.needs_ascii(_Out(encoding="cp1252")) is True
    assert cli.needs_ascii(_Out(encoding="ascii")) is True
    monkeypatch.setenv("TERM", "dumb")
    assert cli.needs_ascii(_Out(encoding="utf-8")) is True


def _interactive(monkeypatch, tmp_path, out, **kw):
    monkeypatch.setattr("ai_runtime_rex.core.cli.tty.snapshot", lambda: (lambda: None))
    monkeypatch.setattr("atexit.register", lambda f: None)
    monkeypatch.setattr("ai_runtime_rex.core.config.paths.state_home", lambda: tmp_path / "state")
    monkeypatch.setattr(cli, "shell_banner", lambda cfg: "shell: X")

    class _NoInput:
        def read(self, prompt):
            raise EOFError
    monkeypatch.setattr(cli, "ReadlineInterface", lambda history, completer=None: _NoInput())
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(cli, "_ASKER", None)
    monkeypatch.chdir(tmp_path)
    config = Config({"liteLLM": {"model": "sonnet", "base_url": "http://127.0.0.1:4000/v1"}})
    assert cli.run_interactive(cli.CommandRegistry(), config, **kw) == 0
    return out.getvalue()


def test_repl_prints_the_banner_on_a_terminal(monkeypatch, tmp_path, plain):
    text = _interactive(monkeypatch, tmp_path, _Out(), backend="kiko")
    first, second = text.splitlines()[:2]
    assert first == f"\u259f\u259b rex {cli.core.__version__} \u00b7 sonnet via kiko"
    assert second == f"   {tmp_path} \u00b7 /help"
    assert "endpoint=" not in text


def test_repl_banner_without_backend_shows_the_host_and_ascii(monkeypatch, tmp_path, plain):
    text = _interactive(monkeypatch, tmp_path, _Out(encoding="cp1252"))
    assert text.splitlines()[0] == f">> rex {cli.core.__version__} . sonnet via 127.0.0.1:4000"


def test_repl_with_piped_stdout_has_no_banner(monkeypatch, tmp_path, plain):
    text = _interactive(monkeypatch, tmp_path, _Out(tty=False), backend="kiko")
    assert "\u259f\u259b" not in text and ">> rex" not in text
    assert text.splitlines()[0] == "ai-rex  model=sonnet  endpoint=http://127.0.0.1:4000/v1"


@pytest.mark.parametrize("argv", [["-i", "hi"], ["--jsonl"], ["--acp"]])
def test_no_banner_outside_the_repl(monkeypatch, tmp_path, plain, argv):
    for key in [k for k in __import__("os").environ if k.startswith(("AI_REX_", "LITELLM_", "RUNTIME_"))]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "migrate_legacy_config", lambda: None)
    monkeypatch.setattr(cli, "set_quiet", lambda q: None)
    monkeypatch.setattr(cli, "get_config", lambda: Config({}))
    monkeypatch.setattr("runtime.oneshot.run_oneshot", lambda *a, **k: 0)
    monkeypatch.setattr("ai_runtime_rex.core.cli.run_jsonl", lambda c: 0)
    monkeypatch.setattr("ai_runtime_rex.core.acp.run_acp", lambda c, **k: 0)
    out = _Out()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    monkeypatch.setattr(sys, "argv", ["ai-rex", *argv])
    assert cli.main() == 0
    assert "rex " not in out.getvalue() and "\u259f\u259b" not in out.getvalue()
