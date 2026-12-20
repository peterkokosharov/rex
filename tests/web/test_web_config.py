# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""rex-web.config: defaults, file, REX_WEB_* variables, command line (design D5)."""
import pytest

from ai_runtime_rex.web import config


def write_file(tmp_path, body):
    p = tmp_path / "rex-web.config"
    p.write_text(body, encoding="utf-8")
    return p


def test_defaults_without_file(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)      # no rex-web.config in the install folder
    cfg = config.load(environ={})
    assert cfg.port == 4100
    assert cfg.endpoint == "" and cfg.model == ""     # the child resolves the engine settings itself
    assert cfg.local_tools is False                    # R4: the guard unless --local-tools is asked for
    assert cfg.source == ""


def test_file_then_env_then_command_line(tmp_path):
    f = write_file(tmp_path, "[web]\nendpoint = http://ini:1\nmodel = ini-model ; comment\nport = 4200\n"
                             "language = bg_BG.UTF-8\nlocal_tools = yes\nunknown = x\n")
    cfg = config.load(str(f), environ={})
    assert (cfg.endpoint, cfg.model, cfg.port, cfg.language, cfg.local_tools) == \
        ("http://ini:1", "ini-model", 4200, "bg", True)
    env = {"REX_WEB_MODEL": "env-model", "REX_WEB_PORT": "4300", "REX_WEB_LANG": "de-AT", "REX_WEB_ENDPOINT": ""}
    cfg = config.load(str(f), environ=env)
    assert (cfg.endpoint, cfg.model, cfg.port, cfg.language) == ("http://ini:1", "env-model", 4300, "de")
    cfg = config.load(str(f), environ=env, overrides={"port": "0"})
    assert cfg.port == 0


def test_config_env_names_the_file(tmp_path):
    f = write_file(tmp_path, "[web]\nworkspace = /w\n")
    assert config.load(environ={"REX_WEB_CONFIG": str(f)}).workspace == "/w"


def test_file_in_the_install_folder(monkeypatch, tmp_path):
    write_file(tmp_path, "[web]\nmodel = m9\n")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    assert config.load(environ={}).model == "m9"


@pytest.mark.parametrize("body", ["[web]\nport = abc\n", "[web]\nport = 70000\n",
                                  "[web]\nlocal_tools = maybe\n", "not an ini"])
def test_bad_values(tmp_path, body):
    with pytest.raises(config.ConfigError):
        config.load(str(write_file(tmp_path, body)), environ={})


def test_named_file_must_exist_and_be_absolute(tmp_path):
    with pytest.raises(config.ConfigError):
        config.load(str(tmp_path / "missing.config"), environ={})
    with pytest.raises(config.ConfigError):
        config.load("relative.config", environ={})


@pytest.mark.parametrize("value,want", [("bg", "bg"), ("ZH_cn", "zh"), ("fr-FR", "fr"), ("ru_RU.UTF-8", "ru"),
                                        ("xx", ""), ("", ""), ("C", "")])
def test_normalize_lang(value, want):
    assert config.normalize_lang(value) == want
