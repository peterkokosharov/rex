# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""bug1: ``context_window`` in ``[backend.NAME]`` of rex.config, its precedence, ``--show-config`` and the
startup warning that names the config actually in use."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import runtime.__main__ as cli
from ai_runtime_rex.runtime import rexconfig as rc
from ai_runtime_rex.runtime.envconfig import env_config
from ai_runtime_rex.core.agent.context import resolve_context_window_info

TEXT = """\
[backend]
default = nemo

[backend.nemo]
base_url = http://127.0.0.1:4555/v1
model = nemotron-ultra
context_window = 131072
max_tokens = 4096

[backend.plain]
base_url = http://127.0.0.1:4556/v1
model = other
"""


def _write(tmp_path, text=TEXT) -> Path:
    path = tmp_path / "rex.config"
    path.write_text(text, encoding="utf-8")
    return path


def _clean(monkeypatch):
    for var in ("AI_REX_MODEL", "AI_REX_BACKEND", "AI_REX_CONFIG", "AI_REX_AGENT__CONTEXT_WINDOW",
                "AI_REX_BASE_URL", "AI_REX_PORT", "AI_REX_TIMEOUT"):
        monkeypatch.delenv(var, raising=False)


def _main(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["ai-rex", *argv])
    code = cli.main()
    cap = capsys.readouterr()
    return code, cap.out, cap.err


# --- parsing -------------------------------------------------------------------------------------------------

def test_parse_context_window(tmp_path):
    conf = rc.load(_write(tmp_path))
    assert conf.backend("nemo")["context_window"].value == 131072
    assert conf.backend("nemo")["max_tokens"].value == 4096
    assert "context_window" not in conf.backend("plain")


@pytest.mark.parametrize("bad", ["abc", "0", "-5", "1.5", "128k"])
def test_context_window_must_be_a_positive_whole_number(tmp_path, bad):
    path = _write(tmp_path, f"[backend.x]\ncontext_window = {bad}\n")
    with pytest.raises(rc.RexConfigError) as err:
        rc.load(path)
    assert "context_window" in str(err.value) and "line 2" in str(err.value)


def test_unknown_key_still_rejected(tmp_path):
    with pytest.raises(rc.RexConfigError, match="unknown key"):
        rc.load(_write(tmp_path, "[backend.x]\ncontext_size = 5\n"))


# --- precedence ----------------------------------------------------------------------------------------------

def _config(tmp_path, monkeypatch, backend="nemo", model=None):
    _clean(monkeypatch)
    sel = rc.select(_write(tmp_path), backend)
    origins: dict = {}
    cfg = env_config(model=model, file=sel.endpoint(), origins=origins)
    return cfg, origins


def test_file_value_applies_to_the_backend_model(tmp_path, monkeypatch):
    cfg, origins = _config(tmp_path, monkeypatch)
    assert resolve_context_window_info("nemotron-ultra", cfg) == (131072, "config")
    assert "rex.config:" in origins["context_window"]


def test_file_value_does_not_apply_to_another_model(tmp_path, monkeypatch):
    cfg, origins = _config(tmp_path, monkeypatch, model="gpt-x")
    assert resolve_context_window_info("gpt-x", cfg)[1] != "config"
    assert "context_window" not in origins


def test_env_beats_file(tmp_path, monkeypatch):
    _clean(monkeypatch)
    monkeypatch.setenv("AI_REX_AGENT__CONTEXT_WINDOW", "64000")
    sel = rc.select(_write(tmp_path), "nemo")
    origins: dict = {}
    cfg = env_config(file=sel.endpoint(), origins=origins)
    assert resolve_context_window_info("nemotron-ultra", cfg) == (64000, "config")
    assert origins["context_window"] == "env AI_REX_AGENT__CONTEXT_WINDOW"


def test_file_beats_endpoint_probe_and_default(tmp_path, monkeypatch):
    cfg, _ = _config(tmp_path, monkeypatch)
    assert resolve_context_window_info("nemotron-ultra", cfg, endpoint=lambda m: 1234) == (131072, "config")
    cfg, _ = _config(tmp_path, monkeypatch, backend="plain")
    assert resolve_context_window_info("other", cfg) == (200_000, "default")


# --- --show-config -------------------------------------------------------------------------------------------

def _row(out):
    return [ln for ln in out.splitlines() if ln.split() and ln.split()[0] == "context_window"][0]


def test_show_config_row(tmp_path, monkeypatch, capsys):
    _clean(monkeypatch)
    code, out, err = _main(monkeypatch, capsys, "--config", str(_write(tmp_path)), "--show-config")
    assert code == 0, err
    assert "131072" in _row(out) and "rex.config:" in _row(out)


def test_show_config_row_from_env_and_default(tmp_path, monkeypatch, capsys):
    _clean(monkeypatch)
    code, out, _ = _main(monkeypatch, capsys, "--config", str(_write(tmp_path)), "--backend", "plain",
                         "--show-config")
    assert "[default" in _row(out)
    monkeypatch.setenv("AI_REX_AGENT__CONTEXT_WINDOW", "64000")
    code, out, _ = _main(monkeypatch, capsys, "--config", str(_write(tmp_path)), "--show-config")
    assert "64000" in _row(out) and "[env AI_REX_AGENT__CONTEXT_WINDOW]" in _row(out)


# --- warning text --------------------------------------------------------------------------------------------

def _warn(capsys, where):
    cli._DEFAULT_WINDOW_HINTED.clear()
    cli._CONTEXT_WHERE.clear()
    cli._CONTEXT_WHERE.update(where)
    how = where.get("how", "").format(model="nemotron-ultra") + ", or set the environment variable " \
        + cli.CONTEXT_ENV + "=<tokens>"
    notice = f"Context size of model nemotron-ultra is unknown (default 32k); {how}."
    cli._on_context({"model": "nemotron-ultra", "source": "default", "limit": 32000, "notice": notice})
    return capsys.readouterr().err


def test_warning_names_rex_config(tmp_path, monkeypatch, capsys):
    _clean(monkeypatch)
    sel = rc.select(_write(tmp_path), "plain")
    text = _warn(capsys, cli.context_where(sel, None, None))
    assert "set context_window in [backend.plain] of " in text
    assert str(sel.config.path) in text
    assert "AI_REX_AGENT__CONTEXT_WINDOW" in text
    assert "models.nemotron-ultra.context_window" not in text


def test_warning_names_yaml_key(capsys):
    text = _warn(capsys, cli.context_where(rc.Selection(), "/x/config.yaml", None))
    assert "models.nemotron-ultra.context_window" in text and "/x/config.yaml" in text
    assert "AI_REX_AGENT__CONTEXT_WINDOW" in text


def test_warning_without_any_config_file(capsys):
    where = cli.context_where(rc.Selection(origin="no install folder (running from a checkout)"), None, None)
    text = _warn(capsys, where)
    assert "--config" in text and "AI_REX_AGENT__CONTEXT_WINDOW" in text
    assert "models.nemotron-ultra" not in text
