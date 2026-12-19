# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License
"""rex.config: where it is found, precedence (flag > env > file > default), clear errors, keys never stored or
printed, the older ai-rex.json fallback, ``--show-config``, and that the installer never overwrites it."""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

import runtime.__main__ as cli
from ai_runtime_rex.runtime import rexconfig as rc
from ai_runtime_rex.runtime.envconfig import env_config, resolve_endpoint
from ai_runtime_rex.core.config import Config

ROOT = Path(__file__).resolve().parents[1]
SECRET = "sk-THIS-MUST-NEVER-APPEAR-0123456789"

CONFIG = """\
# test config
[backend]
default = local

[backend.local]
provider = openai
base_url = http://127.0.0.1:4555/v1
model = file-model
timeout = 42

[backend.paid]
base_url = https://api.example.test/v1
model = paid-model
api_key_env = REX_TEST_KEY
max_tokens = 1234

[tools]
shell = cmd

[permissions]
allow_buffer_size = 77
"""


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("AI_REX_", "LITELLM_", "RUNTIME_")) or name in (
                "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "REX_TEST_KEY"):
            monkeypatch.delenv(name)


def _write(tmp_path, text=CONFIG, name="rex.config"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _endpoint(sel, environ=None, **flags):
    origins: dict = {}
    out = resolve_endpoint(environ=environ or {}, file=sel.endpoint(), origins=origins, **flags)
    return out, origins


# --- finding the file --------------------------------------------------------------------------------------

def test_install_folder_file_is_found(tmp_path):
    path = _write(tmp_path)
    assert rc.locate(None, {}, install=tmp_path) == (path, "install folder")


def test_missing_file_means_no_config(tmp_path):
    path, why = rc.locate(None, {}, install=tmp_path)
    assert path is None and "no rex.config" in why
    assert rc.locate(None, {}, install=None)[0] is None
    sel = rc.select(None, None, {}, install=tmp_path)
    assert sel.config is None and sel.backend is None and sel.endpoint() == {}


def test_named_file_that_is_missing_is_an_error(tmp_path):
    with pytest.raises(rc.RexConfigError, match="--config .*file not found"):
        rc.locate(tmp_path / "nope.config", {}, install=None)
    with pytest.raises(rc.RexConfigError, match="AI_REX_CONFIG=.*file not found"):
        rc.locate(None, {"AI_REX_CONFIG": str(tmp_path / "nope.config")}, install=None)


def test_flag_beats_env_beats_install_folder(tmp_path):
    inst = _write(tmp_path)
    env_file = _write(tmp_path, name="env.config")
    flag_file = _write(tmp_path, name="flag.config")
    env = {"AI_REX_CONFIG": str(env_file)}
    assert rc.locate(flag_file, env, install=tmp_path) == (flag_file, "--config")
    assert rc.locate(None, env, install=tmp_path) == (env_file, "AI_REX_CONFIG")
    assert rc.locate(None, {}, install=tmp_path) == (inst, "install folder")


def test_yaml_config_keeps_the_old_loader():
    assert rc.is_legacy("config.yaml") and rc.is_legacy("x.YML")
    assert not rc.is_legacy("rex.config") and not rc.is_legacy("my.ini")


# --- backend selection and precedence ----------------------------------------------------------------------

def test_default_backend_and_selection_order(tmp_path):
    path = _write(tmp_path)
    assert rc.select(path, None, {}).backend == "local"
    sel = rc.select(path, None, {"AI_REX_BACKEND": "paid"})
    assert (sel.backend, sel.backend_origin) == ("paid", "env AI_REX_BACKEND")
    sel = rc.select(path, "local", {"AI_REX_BACKEND": "paid"})
    assert (sel.backend, sel.backend_origin) == ("local", "--backend")


def test_unknown_backend_names_the_known_ones(tmp_path):
    with pytest.raises(rc.RexConfigError, match=r"no section \[backend.nope\].*local, paid"):
        rc.select(_write(tmp_path), "nope", {})


def test_backend_without_any_config_is_an_error(tmp_path):
    with pytest.raises(rc.RexConfigError, match="--backend kiko: no rex.config found"):
        rc.select(None, "kiko", {}, install=tmp_path)


def test_file_values_are_used_when_no_flag_or_env(tmp_path):
    out, origins = _endpoint(rc.select(_write(tmp_path), None, {}))
    assert out["base_url"] == "http://127.0.0.1:4555/v1" and out["model"] == "file-model" and out["timeout"] == 42
    assert origins["model"].startswith("file ") and origins["model"].endswith("rex.config:8")


@pytest.mark.parametrize("flags, env, expect_model, expect_url, model_src", [
    ({}, {}, "file-model", "http://127.0.0.1:4555/v1", "file"),
    ({}, {"AI_REX_MODEL": "env-m", "AI_REX_BASE_URL": "http://env:1"}, "env-m", "http://env:1", "env AI_REX_MODEL"),
    ({"model": "flag-m", "base_url": "http://flag:2"}, {"AI_REX_MODEL": "env-m", "AI_REX_BASE_URL": "http://env:1"},
     "flag-m", "http://flag:2", "flag --model"),
    ({}, {"AI_REX_PORT": "4999"}, "file-model", "http://127.0.0.1:4999", "file"),
    ({"port": 4111}, {"AI_REX_BASE_URL": "http://env:1"}, "file-model", "http://127.0.0.1:4111", "file"),
])
def test_precedence_flag_env_file(tmp_path, flags, env, expect_model, expect_url, model_src):
    out, origins = _endpoint(rc.select(_write(tmp_path), None, {}), environ=env, **flags)
    assert out["model"] == expect_model and out["base_url"] == expect_url
    assert origins["model"].startswith(model_src)


def test_defaults_without_a_file():
    out, origins = _endpoint(rc.Selection())
    assert out["model"] == "sonnet" and out["base_url"] == "http://127.0.0.1:4000" and "timeout" not in out
    assert origins["model"] == "default" and origins["base_url"] == "default"


def test_timeout_env_beats_file(tmp_path):
    out, origins = _endpoint(rc.select(_write(tmp_path), None, {}), environ={"AI_REX_TIMEOUT": "9"})
    assert out["timeout"] == 9.0 and origins["timeout"] == "env AI_REX_TIMEOUT"


def test_api_key_env_names_the_variable(tmp_path):
    sel = rc.select(_write(tmp_path), "paid", {})
    out, origins = _endpoint(sel, environ={"REX_TEST_KEY": SECRET})
    assert out["api_key"] == SECRET
    assert SECRET not in repr(origins) and origins["api_key"].startswith("set (env REX_TEST_KEY")
    with pytest.raises(ValueError, match="REX_TEST_KEY is not set") as err:
        _endpoint(sel, environ={})
    assert "rex.config:14" in str(err.value)
    out, origins = resolve_endpoint(environ={}, file=sel.endpoint(), origins=(o := {}), strict=False), o
    assert o["api_key"].startswith("missing")


def test_file_api_key_env_beats_env_key(tmp_path):
    # Key isolation (cleanup step 5): a backend naming api_key_env never gets AI_REX_API_KEY.
    sel = rc.select(_write(tmp_path), "paid", {})
    out, origins = _endpoint(sel, environ={"AI_REX_API_KEY": "k-env", "REX_TEST_KEY": SECRET})
    assert out["api_key"] == SECRET and "REX_TEST_KEY" in origins["api_key"]


def test_env_config_max_tokens_from_file(tmp_path, monkeypatch):
    sel = rc.select(_write(tmp_path), "paid", {})
    monkeypatch.setenv("REX_TEST_KEY", SECRET)
    origins: dict = {}
    cfg = env_config(file=sel.endpoint(), origins=origins)
    assert cfg.get("liteLLM.max_tokens") == 1234 and origins["max_tokens"].startswith("file ")
    monkeypatch.setenv("AI_REX_MAX_TOKENS", "99")
    cfg = env_config(file=sel.endpoint(), origins=(o := {}))
    assert cfg.get("liteLLM.max_tokens") is None and o["max_tokens"] == "env AI_REX_MAX_TOKENS"


# --- bad files: clear errors with file and line, never a value -----------------------------------------------

@pytest.mark.parametrize("text, line, words", [
    ("[backend.x]\nmodel = m\nthis is junk\n", 3, "not a 'key = value' line"),
    ("model = m\n", 1, "after a [section] header"),
    ("[backend.x]\nmodel = a\nmodel = b\n", 3, "appears twice"),
    ("[backend.x]\nmodel = a\n[backend.x]\n", 3, "appears twice"),
    ("[weird]\nx = 1\n", 1, "unknown section [weird]"),
    ("[backend.x]\n\ncolour = red\n", 3, "unknown key 'colour'"),
    ("[backend.x]\nprovider = mistral\n", 2, "provider must be one of"),
    ("[backend.x]\nbase_url = ftp://x\n", 2, "base_url must start with http"),
    ("[backend.x]\ntimeout = soon\n", 2, "timeout must be a number"),
    ("[backend.x]\nmax_tokens = -5\n", 2, "max_tokens must be a whole number"),
    ("[tools]\nshell = fish\n", 2, "shell must be one of"),
    ("[permissions]\nallow_buffer_size = 9999999\n", 2, "allow_buffer_size"),
    ("[backend]\ndefault = ghost\n[backend.x]\nmodel = m\n", 2, "names no [backend.ghost] section"),
])
def test_bad_file_names_file_and_line(tmp_path, text, line, words):
    path = _write(tmp_path, text)
    with pytest.raises(rc.RexConfigError) as err:
        rc.load(path)
    msg = str(err.value)
    assert msg.startswith(f"{path}, line {line}:") and words in msg, msg


@pytest.mark.parametrize("key", ["api_key", "key", "token", "secret", "password"])
def test_keys_are_never_stored_in_the_file(tmp_path, key):
    path = _write(tmp_path, f"[backend.x]\nmodel = m\n{key} = {SECRET}\n")
    with pytest.raises(rc.RexConfigError) as err:
        rc.load(path)
    assert f"line 3: API keys are never stored" in str(err.value) and SECRET not in str(err.value)


def test_key_pasted_into_api_key_env_is_refused_without_echo(tmp_path):
    path = _write(tmp_path, f"[backend.x]\napi_key_env = {SECRET}\n")
    with pytest.raises(rc.RexConfigError) as err:
        rc.load(path)
    assert "line 2: api_key_env is the NAME" in str(err.value) and SECRET not in str(err.value)


def test_junk_line_holding_a_key_is_not_echoed(tmp_path):
    path = _write(tmp_path, f"[backend.x]\n{SECRET}\n")
    with pytest.raises(rc.RexConfigError) as err:
        rc.load(path)
    assert "line 2" in str(err.value) and SECRET not in str(err.value)


def test_not_utf8_is_a_clear_error(tmp_path):
    path = tmp_path / "rex.config"
    path.write_bytes(b"[tools]\nshell = \xff\xfe\n")
    with pytest.raises(rc.RexConfigError, match="not UTF-8"):
        rc.load(path)


def test_empty_value_means_not_set_and_comments_work(tmp_path):
    cfg = rc.load(_write(tmp_path, "; c\n[backend.x]\nmodel =\nbase_url = http://h:1/v1  # inline\n"))
    assert "model" not in cfg.backends["x"] and cfg.backends["x"]["base_url"].value == "http://h:1/v1"


# --- the shipped example -------------------------------------------------------------------------------------

def test_shipped_example_parses_with_all_backends():
    cfg = rc.load(ROOT / "rex.config.example")
    urls = {name: s["base_url"].value for name, s in cfg.backends.items()}
    assert urls["kiko"] == "http://127.0.0.1:4000/v1" and urls["litellm"] == "http://127.0.0.1:4001/v1"
    assert urls["openrouter"] == "https://openrouter.ai/api/v1" and urls["openai"] == "https://api.openai.com/v1"
    assert urls["gemini"] == "https://generativelanguage.googleapis.com/v1beta/openai/"
    assert "gemini-openai" not in urls
    assert cfg.backends["claude"]["provider"].value == "anthropic"
    assert cfg.default.value == "kiko" and cfg.permissions["allow_buffer_size"].value == 1024
    for name, section in cfg.backends.items():
        if name not in ("kiko", "litellm"):
            assert section["api_key_env"].value.endswith("_API_KEY"), name


# --- shell and allow buffer: file level and the ai-rex.json fallback ---------------------------------------------

def _files(*paths):
    present = {p.replace("\\", "/") for p in paths}
    return lambda p: str(p).replace("\\", "/") in present


def test_shell_from_rex_config_beats_the_old_ai_rex_json(tmp_path):
    (tmp_path / "ai-rex.json").write_text('{"tools": {"shell": "bash", "shell_path": "E:/G/bash.exe"}}',
                                          encoding="utf-8")
    sel = rc.select(_write(tmp_path, "[tools]\nshell = powershell\nshell_path = C:/P/pwsh.exe\n"), None, {})
    cfg = Config({})
    origin = cli.apply_shell_choice(cfg, None, cli.ShellSeams(environ={}, install=tmp_path, nt=True, rex=sel,
                                                             isfile=_files("E:/G/bash.exe", "C:/P/pwsh.exe")))
    assert cfg.get("tools.shell") == "powershell" and cfg.get("tools.shell_path") == "C:/P/pwsh.exe"
    assert origin.startswith("file ") and origin.endswith(":2")


def test_old_ai_rex_json_is_still_read_without_a_shell_in_rex_config(tmp_path):
    (tmp_path / "ai-rex.json").write_text('{"tools": {"shell": "bash", "shell_path": "E:/G/bash.exe"}}',
                                          encoding="utf-8")
    sel = rc.select(_write(tmp_path, "[permissions]\nallow_buffer_size = 3\n"), None, {})
    cfg = Config({})
    origin = cli.apply_shell_choice(cfg, None, cli.ShellSeams(environ={}, install=tmp_path, nt=True, rex=sel,
                                                             isfile=_files("E:/G/bash.exe")))
    assert cfg.get("tools.shell") == "bash" and cfg.get("tools.shell_path") == "E:/G/bash.exe"
    assert "ai-rex.json" in origin


def test_shell_flag_and_env_beat_rex_config(tmp_path):
    sel = rc.select(_write(tmp_path), None, {})
    cfg = Config({})
    assert cli.apply_shell_choice(cfg, "bash", cli.ShellSeams(environ={}, install=None, nt=True, rex=sel)) == "flag --shell"
    cfg = Config({})
    assert cli.apply_shell_choice(cfg, None, cli.ShellSeams(environ={"AI_REX_SHELL": "powershell"}, install=None,
                                                           nt=True, rex=sel)) == "env AI_REX_SHELL"
    assert cfg.get("tools.shell") == "powershell"


def test_missing_shell_path_in_rex_config_warns(tmp_path):
    sel = rc.select(_write(tmp_path, "[tools]\nshell = bash\nshell_path = E:/gone/bash.exe\n"), None, {})
    cfg, err = Config({}), io.StringIO()
    cli.apply_shell_choice(cfg, None, cli.ShellSeams(environ={}, install=None, nt=True, rex=sel, isfile=_files(),
                                                    err=err))
    assert cfg.get("tools.shell") == "bash" and cfg.get("tools.shell_path") is None
    assert "E:/gone/bash.exe" in err.getvalue() and "not found" in err.getvalue()


def test_allow_buffer_precedence(tmp_path):
    sel = rc.select(_write(tmp_path), None, {})
    cfg = Config({})
    assert cli.apply_allow_buffer(cfg, None, True, {}, file=sel.permission("allow_buffer_size")).startswith("file ")
    assert cfg.get("permissions.allow_buffer_size") == 77
    cfg = Config({})
    cli.apply_allow_buffer(cfg, None, True, {"AI_REX_ALLOW_BUFFER": "5"}, file=sel.permission("allow_buffer_size"))
    assert cfg.get("permissions.allow_buffer_size") == 5
    cfg = Config({})
    cli.apply_allow_buffer(cfg, "9", True, {"AI_REX_ALLOW_BUFFER": "5"}, file=sel.permission("allow_buffer_size"))
    assert cfg.get("permissions.allow_buffer_size") == 9


# --- ai-rex --show-config and --backend end to end ---------------------------------------------------------

def _main(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["ai-rex", *argv])
    code = cli.main()
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_show_config_tells_where_each_value_came_from(tmp_path, monkeypatch, capsys):
    path = _write(tmp_path)
    monkeypatch.setenv("AI_REX_MODEL", "env-model")
    monkeypatch.setenv("REX_TEST_KEY", SECRET)
    code, out, err = _main(monkeypatch, capsys, "--config", str(path), "--backend", "paid", "--timeout", "7",
                           "--show-config")
    assert code == 0, err
    lines = {line.split()[0]: line for line in out.splitlines()[1:] if line.strip()}
    assert "paid" in lines["backend"] and "[--backend]" in lines["backend"]
    assert "env-model" in lines["model"] and "[env AI_REX_MODEL]" in lines["model"]
    assert "https://api.example.test/v1" in lines["base_url"] and "rex.config:12]" in lines["base_url"]
    assert "7.0" in lines["timeout"] and "[flag --timeout]" in lines["timeout"]
    assert " set " in lines["api"] and "REX_TEST_KEY" in lines["api"]
    assert "cmd" in lines["shell"] and "rex.config:18]" in lines["shell"]
    assert "77" in lines["allow_buffer_size"]
    assert SECRET not in out and SECRET not in err


def test_show_config_with_a_missing_key_does_not_fail(tmp_path, monkeypatch, capsys):
    code, out, err = _main(monkeypatch, capsys, "--config", str(_write(tmp_path)), "--backend", "paid",
                           "--show-config")
    assert code == 0, err
    assert any(line.split()[:3] == ["api", "key", "missing"] for line in out.splitlines())


def test_run_with_a_missing_key_is_a_usage_error(tmp_path, monkeypatch, capsys):
    code, out, err = _main(monkeypatch, capsys, "--config", str(_write(tmp_path)), "--backend", "paid",
                           "-i", "hi", "--no-tools")
    assert code == 2 and "REX_TEST_KEY is not set" in err


def test_bad_file_stops_ai_rex_with_file_and_line(tmp_path, monkeypatch, capsys):
    path = _write(tmp_path, "[backend.x]\nnonsense\n")
    code, out, err = _main(monkeypatch, capsys, "--config", str(path), "--show-config")
    assert code == 2 and f"{path}, line 2" in err


def test_env_ai_rex_config_is_read(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AI_REX_CONFIG", str(_write(tmp_path)))
    code, out, err = _main(monkeypatch, capsys, "--show-config")
    assert code == 0 and "(AI_REX_CONFIG)" in out and "file-model" in out


def test_backend_with_yaml_config_is_refused(tmp_path, monkeypatch, capsys):
    (tmp_path / "c.yaml").write_text("liteLLM:\n  model: m\n", encoding="utf-8")
    code, out, err = _main(monkeypatch, capsys, "--config", str(tmp_path / "c.yaml"), "--backend", "x")
    assert code == 2 and "--backend needs a rex.config" in err


# --- installer -----------------------------------------------------------------------------------------------

def _install(dest, *extra):
    return subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "install_ai_rex.py"), str(dest),
                           "--shell", "powershell", *extra], capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL)


def test_installer_creates_rex_config_once_and_never_overwrites_it(tmp_path):
    dest = tmp_path / "ai-rex"
    r = _install(dest)
    assert r.returncode == 0, r.stderr
    example = (ROOT / "rex.config.example").read_text(encoding="utf-8")
    assert (dest / "rex.config.example").read_text(encoding="utf-8") == example
    assert rc.load(dest / "rex.config").default.value == "kiko"
    assert "created from rex.config.example" in r.stdout
    mine = "# my own settings\n[backend]\ndefault = mine\n[backend.mine]\nmodel = x\n[tools]\nshell = cmd\n"
    (dest / "rex.config").write_text(mine, encoding="utf-8")
    (dest / "rex.config.example").write_text("stale", encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "install_ai_rex.py"), str(dest)],
                       capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    assert (dest / "rex.config").read_text(encoding="utf-8") == mine and "kept as it was" in r.stdout
    assert (dest / "rex.config.example").read_text(encoding="utf-8") == example  # the example is refreshed


def test_installed_ai_rex_reads_its_rex_config(tmp_path):
    dest = tmp_path / "ai-rex"
    assert _install(dest).returncode == 0
    (dest / "rex.config").write_text("[backend]\ndefault = here\n[backend.here]\nmodel = installed-model\n"
                                     "base_url = http://127.0.0.1:4777/v1\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AI_REX_", "PYTHONPATH"))}
    env["PYTHONPATH"] = str(dest / "lib")
    r = subprocess.run([sys.executable, "-P", "-m", "runtime", "--show-config"], capture_output=True, text=True,
                       env=env, cwd=tmp_path, timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    assert "installed-model" in r.stdout and "(install folder)" in r.stdout and "4777" in r.stdout
