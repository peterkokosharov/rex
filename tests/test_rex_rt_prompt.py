# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""``rex rt`` with no arguments: the rex parts (``ai_runtime_rex.rt``) on ``rexlib.cli``: gateway file, banner,
rex tools and permission rules, and the launchers (checkout and ``rex`` through Python) with piped input.
``rex rt ARGS`` = ``ai-rex ARGS`` stays covered by ``tests/test_rex_rt.py``. No network: a closed local port."""

from __future__ import annotations

import io
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

import ai_runtime_rex
from ai_runtime_rex.rt import parts
from rexlib import GatewayConfig, GatewayOptions, cli, detect_container
from rexlib.testing import FakeProvider, reply, tool_call

ROOT = Path(__file__).resolve().parent.parent
WIN = sys.platform == "win32"


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_config_path_order(tmp_path):
    assert parts.config_path({}, install=None) == parts.BUILT_IN
    (tmp_path / "gateway.toml").write_text("", encoding="utf-8")
    assert parts.config_path({}, install=tmp_path) == tmp_path / "gateway.toml"
    assert parts.config_path({"AI_REX_GATEWAY": "x.toml"}, install=tmp_path) == Path("x.toml")


def test_built_in_gateway_file_and_banner(tmp_path):
    config = GatewayConfig.from_toml(parts.BUILT_IN)
    assert config.targets()[:3] == ("main", "small", "large")
    assert all(m.base_url == "http://127.0.0.1:4000/v1" and m.key_env is None for m in config.models.values())
    text = parts.banner(config, tmp_path)
    assert f"rex {ai_runtime_rex.__version__}" in text and "sonnet via kiko" in text and str(tmp_path) in text
    assert text.endswith(parts.TOOLS_LINE) and "/help" in text


def test_rex_rules_in_local_mode(tmp_path):
    decide = parts.rex_policy(tmp_path).decide
    assert decide is not None

    def verdict(name, **args):
        return decide(rexlib_call(name, args), args)[0]

    assert verdict("fileops", operation="read", path="a.txt") == "allow"
    assert verdict("fileops", operation="write", path="a.txt", content="x") == "ask"
    assert verdict("bash", command="make") == "ask"  # not on the allowed list
    assert verdict("bash", command="ls") == "allow"  # on it (step 7g)
    assert verdict("webfetch", url="https://example.org") == "ask"
    opts = parts.options(tmp_path)
    assert opts.outward == {"webfetch", "websearch", "bash"} and str(tmp_path) in (opts.system or "")


def rexlib_call(name, args):
    from rexlib import ToolCall
    return ToolCall(id="c1", function={"name": name, "arguments": ""})


def test_default_tools_are_the_rex_tools_in_local_mode():
    tools = parts.default_tools()
    assert [t.name for t in tools] == ["fileops", "edit", "bash", "git", "webfetch", "websearch"]


def test_a_session_with_the_rex_parts(tmp_path, monkeypatch):
    """A read runs unasked, a command asks and is denied: the ai-rex rule in local mode."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "notes.txt").write_text("rexlib rocks\n", encoding="utf-8")
    script = [reply(tool_calls=[tool_call("fileops", operation="read", path="notes.txt")]),
              reply(tool_calls=[tool_call("bash", command="echo hi")]), "Done."]
    fake = FakeProvider(script)
    config = GatewayConfig.from_dict({"models": {"m": {"provider": "fake"}}, "classes": {"main": ["m"]}})
    out, feed = io.StringIO(), iter(["read notes", "n", "/quit"])
    opts = parts.options(tmp_path)
    opts = type(opts)(**{**opts.__dict__, "input_fn": lambda p: next(feed), "output": out,
                         "gateway_options": GatewayOptions(providers={"m": fake})})
    container = detect_container(channel="cli", interactive=True, mode="native", host_app="unknown")
    assert cli.workflow(config, container, tools=parts.default_tools(), options=opts) == 0
    text = out.getvalue()
    assert "rexlib rocks" in fake.requests[1].messages[-1]["content"]  # the read ran without a question
    assert text.count("Permission needed") == 1 and "bash: echo hi" in text
    assert "denied" in fake.requests[2].messages[-1]["content"]


def _env(gateway: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("AI_REX_", "PYTHONPATH"))}
    env["AI_REX_GATEWAY"] = str(gateway)
    return env


def _gateway_file(tmp_path: Path) -> Path:
    path = tmp_path / "gateway.toml"
    path.write_text(f'[models.m]\nprovider = "openai-compatible"\nbase_url = "http://127.0.0.1:{_closed_port()}/v1"\n'
                    '[classes]\nmain = ["m"]\n', encoding="utf-8")
    return path


@pytest.mark.parametrize("how,extra", [("launcher", []), ("python", []), ("launcher", [""]), ("python", [""])],
                         ids=["launcher", "python", "launcher-empty-arg", "python-empty-arg"])
def test_rex_rt_with_piped_input(tmp_path, how, extra):
    """``rex rt`` and ``rex rt ""`` both open the prompt (through the launcher and through ``rex`` in Python)."""
    gateway = _gateway_file(tmp_path)
    if how == "launcher":
        argv = [str(ROOT / "rex.cmd"), "rt", *extra] if WIN else ["sh", str(ROOT / "rex"), "rt", *extra]
        env = _env(gateway)
    else:
        argv = [sys.executable, "-P", "-m", "ai_runtime_rex.cli.launch", "rt", *extra]
        env = {**_env(gateway), "PYTHONPATH": str(ROOT)}
    r = subprocess.run(argv, input="hello\n/cost\n/quit\n", capture_output=True, text=True, encoding="utf-8",
                       env=env, cwd=tmp_path, timeout=120)
    assert r.returncode == 0, r.stderr
    assert f"rex {ai_runtime_rex.__version__}" in r.stdout and "m via 127.0.0.1:" in r.stdout
    assert "rex> hello" in r.stdout and "Error:" in r.stdout and "$0.0000 today" in r.stdout
    assert "\033[" not in r.stdout and "Traceback" not in r.stderr


def test_rex_rt_bad_gateway_file_is_one_line(tmp_path):
    bad = tmp_path / "gateway.toml"
    bad.write_text("[models.m]\nprovider = 'nope'\n", encoding="utf-8")
    r = subprocess.run([sys.executable, "-P", "-m", "ai_runtime_rex.rt"], input="", capture_output=True, text=True,
                       env={**_env(bad), "PYTHONPATH": str(ROOT)}, cwd=tmp_path, timeout=120)
    assert r.returncode == 2 and r.stderr.startswith("rex rt: ") and "Traceback" not in r.stderr


def test_rex_rt_gateway_refusing_the_file_is_one_line(tmp_path):
    """The file parses, but the Gateway refuses it at start (a capped class with an unpriced model)."""
    capped = tmp_path / "gateway.toml"
    capped.write_text('[models.m]\nprovider = "openai-compatible"\nbase_url = "http://127.0.0.1:9/v1"\n'
                      '[classes.main]\nmodels = ["m"]\ndaily_cap_usd = 1.0\n', encoding="utf-8")
    r = subprocess.run([sys.executable, "-P", "-m", "ai_runtime_rex.rt"], input="", capture_output=True, text=True,
                       env={**_env(capped), "PYTHONPATH": str(ROOT)}, cwd=tmp_path, timeout=120)
    assert r.returncode == 2 and "rex rt: " in r.stderr and "no price" in r.stderr and "Traceback" not in r.stderr
