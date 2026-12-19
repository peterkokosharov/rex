# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License
"""Cleanup step 5: base URL used as given, API key isolation per backend, the Windows zip install marker."""

from __future__ import annotations

import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from ai_runtime_rex.core import profiles
from ai_runtime_rex.core.permissions import allow_buffer as ab
from ai_runtime_rex.runtime import rexconfig
from ai_runtime_rex.runtime.envconfig import detect_provider, env_config, resolve_endpoint
from ai_runtime_rex.core.llm.client import ChatMessage, LiteLLMClient
from tests.test_kikolib_pypi import zip_kikolib_extras

ROOT = Path(__file__).resolve().parent.parent
GEMINI_OPENAI = "https://generativelanguage.googleapis.com/v1beta/openai/"


class _Resp:
    status = 200

    def read(self):
        return b'{"data": []}'

    def json(self):
        return {"data": []}

    def iter_lines(self):
        return iter(())

    def close(self):
        pass


class _Http:
    def __init__(self):
        self.urls: list[str] = []

    def request(self, method, url, **kw):
        self.urls.append(url)
        return _Resp()


# --- (a) base URL as given ------------------------------------------------------------------------------------

URL_TABLE = [
    # bare host (every existing config): /v1 is added, compatible
    ("http://127.0.0.1:4000", "http://127.0.0.1:4000/v1/chat/completions", "http://127.0.0.1:4000/v1/models"),
    ("http://127.0.0.1:4000/", "http://127.0.0.1:4000/v1/chat/completions", "http://127.0.0.1:4000/v1/models"),
    ("  http://h:4000/  ", "http://h:4000/v1/chat/completions", "http://h:4000/v1/models"),
    # .../v1 keeps working
    ("http://h:4000/v1", "http://h:4000/v1/chat/completions", "http://h:4000/v1/models"),
    ("http://h:4000/v1/", "http://h:4000/v1/chat/completions", "http://h:4000/v1/models"),
    ("https://api.openai.com/v1", "https://api.openai.com/v1/chat/completions", "https://api.openai.com/v1/models"),
    ("https://openrouter.ai/api/v1", "https://openrouter.ai/api/v1/chat/completions",
     "https://openrouter.ai/api/v1/models"),
    # a path is used as given: Gemini's OpenAI-compatible endpoint
    (GEMINI_OPENAI, "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
     "https://generativelanguage.googleapis.com/v1beta/openai/models"),
    ("https://generativelanguage.googleapis.com/v1beta/openai",
     "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
     "https://generativelanguage.googleapis.com/v1beta/openai/models"),
    # Azure-style deployment path with a query string: path as given, the query stays at the end
    ("https://res.openai.azure.com/openai/deployments/gpt4o?api-version=2024-10-21",
     "https://res.openai.azure.com/openai/deployments/gpt4o/chat/completions?api-version=2024-10-21",
     "https://res.openai.azure.com/openai/deployments/gpt4o/models?api-version=2024-10-21"),
]


@pytest.mark.parametrize(("base", "chat", "models"), URL_TABLE)
def test_endpoint_url_table(base, chat, models):
    http = _Http()
    c = LiteLLMClient(base, "k", "m", http_backend=http)
    list(c.chat_completion([ChatMessage(role="user", content="x")], stream=True))
    c.list_models()
    assert http.urls == [chat, models]


def test_context_probe_uses_the_models_url_of_a_path_base():
    http = _Http()
    LiteLLMClient(GEMINI_OPENAI, "k", "m", http_backend=http).context_window("m")
    assert "https://generativelanguage.googleapis.com/v1beta/openai/models" in http.urls


def test_litellm_model_info_stays_at_the_host_root():
    for base in ("http://h:4000", "http://h:4000/v1"):
        http = _Http()
        LiteLLMClient(base, "k", "m", http_backend=http).context_window("m")
        assert http.urls[0] == "http://h:4000/model/info"


def test_auto_provider_keeps_gemini_openai_path_on_the_openai_wire():
    assert detect_provider("auto", GEMINI_OPENAI) == "openai"
    assert detect_provider("auto", "https://generativelanguage.googleapis.com") == "openai"
    assert detect_provider("auto", "https://api.anthropic.com") == "anthropic"


# --- (b) key isolation ----------------------------------------------------------------------------------------

def _file(**values):
    return {k: (v, "file rex.config:1") for k, v in values.items()}


def test_backend_api_key_env_wins_over_ai_rex_api_key():
    env = {"AI_REX_API_KEY": "generic-secret", "GEMINI_API_KEY": "gemini-secret"}
    out = resolve_endpoint(environ=env, file=_file(base_url=GEMINI_OPENAI, provider="openai",
                                                   api_key_env="GEMINI_API_KEY"))
    assert out["api_key"] == "gemini-secret"


def test_ai_rex_api_key_never_reaches_a_backend_naming_another_variable():
    env = {"AI_REX_API_KEY": "generic-secret"}
    origins: dict[str, str] = {}
    out = resolve_endpoint(environ=env, file=_file(base_url="http://h:4000", api_key_env="OTHER_KEY"),
                           origins=origins, strict=False)
    assert out["api_key"] != "generic-secret"
    assert "OTHER_KEY" in origins["api_key"] and "missing" in origins["api_key"]
    with pytest.raises(ValueError, match="OTHER_KEY"):
        resolve_endpoint(environ=env, file=_file(base_url="http://h:4000", api_key_env="OTHER_KEY"))


def test_ai_rex_api_key_still_used_without_api_key_env():
    out = resolve_endpoint(environ={"AI_REX_API_KEY": "generic"}, file=_file(base_url="http://h:4000"))
    assert out["api_key"] == "generic"


def test_flag_api_key_env_still_wins_over_the_file():
    env = {"AI_REX_API_KEY": "g", "FLAG_KEY": "flag", "FILE_KEY": "file"}
    out = resolve_endpoint(api_key_env="FLAG_KEY", environ=env, file=_file(api_key_env="FILE_KEY"))
    assert out["api_key"] == "flag"


def test_env_config_and_make_llm_do_not_leak(monkeypatch):
    from ai_runtime_rex.runtime.providers import make_llm
    for var in ("AI_REX_BASE_URL", "LITELLM_BASE_URL", "AI_REX_PORT", "AI_REX_PROVIDER", "LITELLM_API_KEY",
                "ANTHROPIC_API_KEY", "AI_REX_LITELLM__API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AI_REX_API_KEY", "generic-secret")
    monkeypatch.setenv("ANT_KEY", "ant-secret")
    cfg = env_config(file=_file(provider="anthropic", api_key_env="ANT_KEY"))
    assert cfg.get("liteLLM.api_key") == "ant-secret"
    monkeypatch.delenv("ANT_KEY")
    cfg = env_config(file=_file(provider="anthropic", api_key_env="ANT_KEY"), strict=False)
    assert cfg.get("liteLLM.api_key") != "generic-secret"
    with pytest.raises(ValueError, match="API key"):
        make_llm(cfg)  # the generic key is not picked up as a fallback either


# --- (c) Windows zip install marker ---------------------------------------------------------------------------

def test_app_toml_ships_the_install_marker_in_rex():
    import tomllib
    cfg = tomllib.loads((ROOT / "packaging" / "app.toml").read_text(encoding="utf-8"))
    files = {f["dest"]: f["src"] for f in cfg["payload"].get("file", [])}
    assert ".ai-rex-install" in files
    assert (ROOT / files[".ai-rex-install"]).is_file()


def _zip_layout(tmp_path: Path) -> Path:
    rex = tmp_path / "apps" / "ai-rex" / "rex"
    for rel in ("ai_runtime_rex/core/permissions/allow_buffer.py", "ai_runtime_rex/core/profiles/__init__.py"):
        (rex / rel).parent.mkdir(parents=True, exist_ok=True)
        (rex / rel).write_text("", encoding="utf-8")
    return rex


def test_zip_layout_is_recognised_as_install(tmp_path):
    rex = _zip_layout(tmp_path)
    ab_file = rex / "ai_runtime_rex/core/permissions/allow_buffer.py"
    pr_file = rex / "ai_runtime_rex/core/profiles/__init__.py"
    assert ab.install_dir(ab_file) is None and profiles.install_dir(pr_file) is None
    (rex / ".ai-rex-install").write_text("x", encoding="utf-8")
    assert ab.install_dir(ab_file) == rex.resolve()
    assert profiles.install_dir(pr_file) == rex.resolve()
    (rex / "rex.config").write_text("", encoding="utf-8")
    assert rexconfig.locate(None, {}, install=rex.resolve()) == (rex.resolve() / "rex.config", "install folder")


def test_installer_layout_still_recognised(tmp_path):
    dest = tmp_path / "dest"
    pr_file = dest / "lib/ai_runtime_rex/core/profiles/__init__.py"
    pr_file.parent.mkdir(parents=True)
    pr_file.write_text("", encoding="utf-8")
    (dest / ".ai-rex-install").write_text("x", encoding="utf-8")
    assert profiles.install_dir(pr_file) == dest.resolve()


def test_built_zip_holds_the_marker_and_reads_its_rex_config(tmp_path):
    out = tmp_path / "dist"
    r = subprocess.run([sys.executable, "-I", str(ROOT / "packaging/vendor/pkgkit/build.py"), "--root", str(ROOT),
                        "--app", str(ROOT / "packaging/app.toml"), "--out", str(out),
                        *zip_kikolib_extras(tmp_path)],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    (zpath,) = out.glob("ai-rex-*-win-x64.zip")
    with zipfile.ZipFile(zpath) as z:
        names = z.namelist()
        top = names[0].split("/")[0]
        assert f"{top}/payload/rex/.ai-rex-install" in names
        z.extractall(tmp_path / "x")
    rex = tmp_path / "x" / top / "payload" / "rex"
    (rex / "rex.config").write_text('[backend]\ndefault = zip\n\n'
                                    '[backend.zip]\nbase_url = http://127.0.0.1:4999\nmodel = zipmodel\n', encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AI_REX_", "LITELLM_"))}
    env["PYTHONPATH"] = str(rex)
    r = subprocess.run([sys.executable, "-P", "-m", "runtime", "--show-config"], cwd=tmp_path, env=env,
                       capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)
    text = r.stdout + r.stderr
    assert "zipmodel" in text and "4999" in text, text
    assert "install folder" in text, text
