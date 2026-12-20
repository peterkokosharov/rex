# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Characterisation of the step-11 complexity hot spots (cleanup plan step 11), written against the code before
the refactor: exact results and error messages of ``resolve_endpoint``, ``rexconfig.parse``, the Anthropic adapter,
``resolve_context_window_info``, ``compact_messages``, ``resolve_shell`` and the MCP config reader for many inputs
(hand-picked plus a seeded random sample).

The golden file ``tests/fixtures/step11_golden.json`` holds the output of the old code; regenerate it only on
purpose with ``REX_WRITE_GOLDEN=1``.
"""

from __future__ import annotations

import itertools
import json
import os
import random
from pathlib import Path

import pytest

from ai_runtime_rex.core.agent import context as ctx
from ai_runtime_rex.core.llm.messages import ChatMessage, ToolCall
from ai_runtime_rex.core.mcp import cliconfig
from ai_runtime_rex.core.tools import bash
from ai_runtime_rex.runtime import envconfig, providers, rexconfig

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "fixtures" / "step11_golden.json"
WRITE = os.environ.get("REX_WRITE_GOLDEN") == "1"


def _golden() -> dict:
    return json.loads(GOLDEN.read_text(encoding="utf-8")) if GOLDEN.is_file() else {}


def check(name: str, value) -> None:
    value = json.loads(json.dumps(value, default=repr))
    if WRITE:
        data = _golden()
        data[name] = value
        GOLDEN.write_text(json.dumps(data, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        return
    assert value == _golden()[name], name


def outcome(fn, *args, **kwargs):
    try:
        return {"ok": fn(*args, **kwargs)}
    except Exception as exc:  # noqa: BLE001 - the error type and text are the characterised behaviour
        return {"error": f"{type(exc).__name__}: {exc}"}


# --- envconfig.resolve_endpoint ------------------------------------------------------------------------------

_ENVS = [
    {}, {"AI_REX_PROVIDER": "anthropic"}, {"AI_REX_PROVIDER": "gemini", "GEMINI_API_KEY": "g"},
    {"AI_REX_BASE_URL": "http://gw:9"}, {"AI_REX_BASE_URL": "gw:9"}, {"LITELLM_BASE_URL": "https://lite/v1"},
    {"AI_REX_PORT": "4100"}, {"AI_REX_PORT": "x"}, {"AI_REX_API_KEY": "k1", "OPENAI_API_KEY": "o"},
    {"ANTHROPIC_API_KEY": "a"}, {"GOOGLE_API_KEY": "gg"}, {"LITELLM_API_KEY": "l", "MY_KEY": "m"},
    {"AI_REX_MODEL": "envm", "AI_REX_TIMEOUT": "33"}, {"AI_REX_TIMEOUT": "0"},
]
_FILES = [
    None, {"provider": ("anthropic", "file f:1")}, {"base_url": ("http://file:1", "file f:2")},
    {"api_key_env": ("MY_KEY", "file f:3")}, {"api_key_env": ("NOPE_KEY", "file f:3")},
    {"model": ("filem", "file f:4"), "timeout": (12.5, "file f:5")}, {"provider": ("gemini", "file f:1")},
]
_ARGS = {
    "model": [None, "flagm"], "port": [None, 5000],
    "base_url": [None, "http://flag:1", "ftp://bad", "https://generativelanguage.googleapis.com",
                 "https://generativelanguage.googleapis.com/v1beta/openai/", "https://api.anthropic.com"],
    "api_key": [None, "argkey"], "provider": [None, "auto", "openai", "anthropic", "gemini", "bogus"],
    "api_key_env": [None, "MY_KEY", "NOPE_KEY"], "timeout": [None, 0, 7.0],
}


def _endpoint_cases():
    rng = random.Random(1129)
    keys = list(_ARGS)
    for _ in range(700):
        args = {k: rng.choice(_ARGS[k]) for k in keys}
        yield args, rng.randrange(len(_ENVS)), rng.randrange(len(_FILES)), rng.random() < 0.5


def test_resolve_endpoint_table():
    rows = []
    for args, env_i, file_i, strict in _endpoint_cases():
        origins: dict = {}
        res = outcome(envconfig.resolve_endpoint, **args, environ=_ENVS[env_i], file=_FILES[file_i],
                      origins=origins, strict=strict)
        rows.append([res, list(origins.items())])  # the inputs are fixed by the seed
    check("resolve_endpoint", rows)


# --- rexconfig.parse ------------------------------------------------------------------------------------------

_REX_TEXTS = [
    "", "[backend]\ndefault = a\n[backend.a]\nmodel = m\nbase_url = http://x:1\n",
    "[backend]\ndefault = b\n[backend.a]\nmodel = m\n", "model = x\n", "[tools]\n[tools]\n",
    "[tools]\nshell = bash\nshell = cmd\n", "[tools]\nnot a line\n", "[weird]\nx = 1\n",
    "[backend.bad name]\nmodel = m\n", "[backend.a]\napi_key = sk-123\n", "[backend.a]\ncolour = red\n",
    "[backend.a]\nprovider = OpenAI\n", "[backend.a]\nprovider = nope\n", "[backend.a]\nbase_url = ftp://x\n",
    "[backend.a]\napi_key_env = OPENAI_API_KEY\n", "[backend.a]\napi_key_env = sk-abcdef\n",
    "[backend.a]\napi_key_env = 9bad\n", "[backend.a]\napi_key_env = " + "A" * 41 + "\n",
    "[backend.a]\ntimeout = 30\n", "[backend.a]\ntimeout = 0\n", "[backend.a]\ntimeout = nan\n",
    "[backend.a]\ntimeout = abc\n", "[backend.a]\nmax_tokens = 100\n", "[backend.a]\nmax_tokens = 0\n",
    "[backend.a]\nmax_tokens = 1.5\n", "[backend.a]\ncontext_window = 131072\n", "[backend.a]\ncontext_window = -1\n",
    "[tools]\nshell = PowerShell\nshell_path = C:/x/pwsh.exe\n", "[tools]\nshell = fish\n",
    "[permissions]\nallow_buffer_size = 2048\n", "[permissions]\nallow_buffer_size = huge\n",
    "[backend]\ndefault = bad name!\n", "[backend.a]\nmodel =\n# c\n; c\n", "[backend.a]\nmodel = m # comment\n",
    "[ backend.a ]\nmodel = m\n",
]


def _setting_dict(rc) -> dict:
    def flat(d):
        return {k: [v.value, v.line] for k, v in d.items()}
    return {"default": [rc.default.value, rc.default.line] if rc.default else None,
            "backends": {b: flat(s) for b, s in rc.backends.items()}, "tools": flat(rc.tools),
            "permissions": flat(rc.permissions)}


def test_rexconfig_parse_table():
    rows = []
    for text in _REX_TEXTS:
        res = outcome(lambda t: _setting_dict(rexconfig.parse(t, Path("rex.config"))), text)
        rows.append([text, res])
    check("rexconfig_parse", rows)


# --- Anthropic adapter -------------------------------------------------------------------------------------------

_BODIES = [
    {"model": "claude-sonnet-5-5", "messages": []},
    {"model": "m", "temperature": 0, "tool_choice": "none",
     "messages": [{"role": "system", "content": "a"}, {"role": "system", "content": ""},
                  {"role": "system", "content": [{"type": "text", "text": "b"}]},
                  {"role": "user", "content": "q"},
                  {"role": "assistant", "content": "thinking", "tool_calls": [
                      {"id": "c1", "function": {"name": "f", "arguments": "{\"x\": 1}"}},
                      {"id": "c2", "function": {"name": "g", "arguments": "not json"}}]},
                  {"role": "tool", "tool_call_id": "c1", "content": "r1"},
                  {"role": "tool", "tool_call_id": "c2", "content": "r2"},
                  {"role": "assistant", "content": ""},
                  {"role": "assistant", "content": "plain"},
                  {"role": "tool", "content": "orphan"}],
     "tools": [{"type": "function", "function": {"name": "f", "description": "d", "parameters": {"type": "object"}}}]},
    {"model": "m", "max_tokens": 9, "messages": [{"role": "weird", "content": "w"}, {"role": "tool", "content": "t"},
                                                 {"role": "user", "content": None}]},
]

_STREAMS = [
    [("message_start", '{"type":"message_start","message":{"usage":{"input_tokens":3}}}'),
     ("", "[DONE]"), ("", ""),
     ("content_block_start", '{"type":"content_block_start","index":0,"content_block":{"type":"text"}}'),
     ("content_block_delta", '{"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"hi"}}'),
     ("content_block_start", '{"type":"content_block_start","index":1,"content_block":{"type":"tool_use","id":"t1","name":"f"}}'),
     ("content_block_start", '{"type":"content_block_start","index":2,"content_block":{"type":"tool_use"}}'),
     ("content_block_delta", '{"type":"content_block_delta","index":2,"delta":{"type":"input_json_delta","partial_json":"{}"}}'),
     ("content_block_delta", '{"type":"content_block_delta","index":9,"delta":{"type":"input_json_delta","partial_json":"x"}}'),
     ("content_block_delta", '{"type":"content_block_delta","index":1,"delta":{"type":"other"}}'),
     ("message_delta", '{"delta":{"stop_reason":"max_tokens"},"usage":{"output_tokens":4}}'),
     ("message_delta", '{"type":"message_delta","delta":{},"usage":{}}'),
     ("ping", '{"type":"ping"}')],
    [("message_delta", '{"type":"message_delta","delta":{"stop_reason":"tool_use"}}')],
    [("x", '{"type":"error","error":{"message":"overloaded"}}')],
    [("x", '{"type":"error"}')],
    [],
]


def test_anthropic_adapter_table():
    requests = [outcome(providers.anthropic_request, b) for b in _BODIES]
    requests.append(outcome(providers.anthropic_request, _BODIES[0], default_max_tokens=77))
    events = [outcome(lambda s: list(providers.anthropic_events(iter(s), model="mm")), s) for s in _STREAMS]
    aggregated = [outcome(lambda s: providers.aggregate(providers.anthropic_events(iter(s))), s) for s in _STREAMS]
    check("anthropic", {"requests": requests, "events": events, "aggregated": aggregated})


# --- context window ---------------------------------------------------------------------------------------------

class _Cfg:
    def __init__(self, data):
        self.data = data

    def get(self, key, default=None):
        return self.data.get(key, default)


class _Info:
    def __init__(self, n):
        self.max_input_tokens = n


class _Registry:
    def get(self, model):
        return {"known": _Info(64_000), "zero": _Info(0)}.get(model)


def _probe(model):
    if model == "boom":
        raise RuntimeError("x")
    return {"probed": 50_000, "neg": -5}.get(model)


def test_context_window_table():
    configs = [None, _Cfg({}), _Cfg({"models": {"Big-1M": {"context_window": 1000}, "big-1m": {"context_window": 7}}}),
               _Cfg({"models": {"big-1m": {"context_window": "bad"}}, "agent.context_window": 2000}),
               _Cfg({"models": "nope", "agent.context_windows": {"Big-1M": 0, "big-1m": 3000}}),
               _Cfg({"agent.context_windows": ["x"]})]
    models = ["", "Big-1M", "known", "zero", "probed", "neg", "boom", "llama-8k", "x-200K-y", "m-1.5m", "tiny-2k"]
    rows = []
    for ci, model, probe in itertools.product(range(len(configs)), models, [None, _probe]):
        rows.append([ci, model, probe is not None,
                     outcome(ctx.resolve_context_window_info, model, configs[ci], _Registry(), probe)])
    check("context_window", rows)


# --- compact_messages ---------------------------------------------------------------------------------------------

def _messages(rng: random.Random) -> list[ChatMessage]:
    out = [ChatMessage(role="system", content="s" * rng.randrange(10, 400))]
    for turn in range(rng.randrange(1, 9)):
        out.append(ChatMessage(role="user", content="u" * rng.choice([5, 300, 4000, 20000])))
        for call in range(rng.randrange(0, 3)):
            cid = f"c{turn}_{call}"
            out.append(ChatMessage(role="assistant", content=None, tool_calls=[
                ToolCall(id=cid, type="function", function={"name": "f", "arguments": "a" * rng.choice([5, 3000])})]))
            if rng.random() < 0.9:
                out.append(ChatMessage(role="tool", tool_call_id=cid, content="t" * rng.choice([10, 2000, 30000])))
        if rng.random() < 0.7:
            out.append(ChatMessage(role="assistant", content="a" * rng.choice([5, 800, 9000])))
    return out


def _dump(messages):
    return [[m.role, len(m.content or ""), (m.content or "")[:12], (m.content or "")[-40:], m.tool_call_id,
             [[tc.id, tc.function] for tc in (m.tool_calls or [])]] for m in messages]


def test_compact_messages_table():
    rng = random.Random(29)
    rows = []
    for _ in range(150):
        msgs = _messages(rng)
        threshold = rng.choice([50, 500, 2000, 8000, 40000])
        target = rng.choice([None, threshold // 3])
        keep = rng.choice([1, 2, 6])
        overhead = rng.choice([0, 100, 5000])
        out, changed = ctx.compact_messages(msgs, threshold, target, keep, overhead)
        rows.append([threshold, target, keep, overhead, changed, _dump(out)])
    check("compact_messages", rows)


# --- resolve_shell --------------------------------------------------------------------------------------------

def test_resolve_shell_table():
    def files(*names):
        return lambda p: p in names
    finders = {
        "none": dict(bash=lambda: None, powershell=lambda: None, cmd=lambda: None),
        "all": dict(bash=lambda: "B:/bash.exe", powershell=lambda: ("P:/pwsh.exe", "PowerShell 7"),
                    cmd=lambda: "C:/cmd.exe"),
        "ps": dict(bash=lambda: None, powershell=lambda: ("P:/powershell.exe", "Windows PowerShell 5.1"),
                   cmd=lambda: "C:/cmd.exe"),
    }
    rows = []
    for choice, nt, fname, path, env, plat in itertools.product(
            ["auto", "bash", "powershell", "cmd", "zsh"], [True, False], list(finders),
            [None, "X:/pwsh.exe", "X:/powershell.exe", "/usr/bin/bash"],
            [None, {}, {"SHELL": "/bin/zsh"}, {"SHELL": "C:/Git/bin/bash.exe"}], [None, "darwin", "freebsd"]):
        shell = bash.resolve_shell(choice, nt, **finders[fname], path=path, environ=env, platform=plat,
                                   isfile=files("X:/pwsh.exe", "X:/powershell.exe", "/usr/bin/bash", "/bin/zsh",
                                                "C:/Git/bin/bash.exe", "/bin/sh"),
                                   executable=lambda p: True,
                                   which=(lambda n: f"/opt/{n}" if n == "bash" else None) if plat else None)
        rows.append(None if shell is None else [shell.kind, shell.path, shell.label])  # inputs: the product order
    check("resolve_shell", rows)


# --- MCP config files -----------------------------------------------------------------------------------------

_MCP_FILES = [
    '{"mcpServers": {"a": {"command": "srv", "args": ["--x", 1], "env": {"K": "${HOME_X:-d}"}, "timeout": 5}}}',
    '{"servers": {"web": {"url": "https://h/mcp", "headers": {"A": "${UNSET_Y}"}, "startupTimeout": 9}}}',
    '{"mcpServers": {"h": {"type": "streamable-http", "url": "", "disabled": true}}}',
    '{"mcpServers": {"c": {"command": ["py", "-m", "x"], "enabled": false, "startup_timeout": 3}}}',
    '{"mcpServers": {"s": {"type": "sse", "url": "http://x"}}}', '{"mcpServers": {"s": {"type": "grpc"}}}',
    '{"mcpServers": {"s": {"command": ""}}}', '{"mcpServers": {"s": {"command": "x", "args": "y"}}}',
    '{"mcpServers": {"bad name": {"command": "x"}}}', '{"mcpServers": {"s": "x"}}', '{"other": 1}', '[1]',
    'not json', '{"mcpServers": {"s": {"transport": "STDIO", "command": "x", "env": "no"}}}',
]


def test_mcp_parse_file_table(tmp_path):
    rows = []
    for i, text in enumerate(_MCP_FILES):
        path = tmp_path / f"m{i}.json"
        path.write_text(text, encoding="utf-8")
        warnings: list[str] = []
        res = outcome(cliconfig.parse_file, path, {"HOME_X": "hx"}, warnings.append, set())
        rows.append([text, json.loads(json.dumps(res).replace(str(path).replace("\\", "\\\\"), "<P>")),
                     [w.replace(str(path), "<P>") for w in warnings]])
    rows.append(outcome(cliconfig.parse_file, tmp_path / "missing.json") != {})
    check("mcp_parse_file", rows)


class _Config:
    def __init__(self, data):
        self.data = dict(data)

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value


def test_mcp_apply_table(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(_MCP_FILES[0], encoding="utf-8")
    bad = tmp_path / "bad.json"
    bad.write_text("not json", encoding="utf-8")
    env_paths = os.pathsep.join([str(bad), str(good)])
    rows = []
    for start, configs, inline, no_mcp, allow, env, trust in itertools.product(
            [{}, {"mcp.servers": {"old": {"command": ["o"]}}, "mcp.trust_readonly": "yes",
                  "permissions.allow": ["x"]}, {"mcp.servers": "junk", "permissions.allow": "junk"}],
            [(), (str(good),)], [(), ("i=echo hi", "w=https://h/x")], [False, True], [(), ("srv", "mcp__a__t*")],
            [{}, {cliconfig.ENV_CONFIG: env_paths, cliconfig.ENV_STARTUP: "20"},
             {cliconfig.ENV_STARTUP: "abc"}, {cliconfig.ENV_STARTUP: "-1"}], [False, True]):
        cfg = _Config(start)
        warnings: list[str] = []
        res = outcome(cliconfig.apply, cfg, configs, inline, no_mcp, allow, env, warnings.append, trust)
        text = json.dumps([res, cfg.data, warnings], sort_keys=True, default=repr)
        for p in (bad, good):
            text = text.replace(json.dumps(str(p))[1:-1], "<P>")
        rows.append(json.loads(text))
    check("mcp_apply", rows)
