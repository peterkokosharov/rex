# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Characterisation of the Claude CLI gateway (cleanup plan step 15), written against the one-file gateway before it
was split into the ``scripts/cgw`` package.

Inputs: ``tests/fixtures/cgw_corpus.json``, recorded from the calls the existing gateway tests make
(``interpret_reply``, ``render_tool_prompt``, ``flatten_messages``, ``tool_spec``, ``build_command``), plus fixed
variants of every reply text (prose before it, a fence around it, text after it, indented), a seeded random sample
for ``check_args`` / ``coerce_integers`` and scripted ``run_tool_turn`` scenarios with a fake clock. Expected values:
``tests/fixtures/cgw_golden.json``, the output of the old code; regenerate it only on purpose with
``REX_WRITE_GOLDEN=1``.
"""

from __future__ import annotations

import importlib.util
import json
import os
import random
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORPUS = json.loads((ROOT / "tests" / "fixtures" / "cgw_corpus.json").read_text(encoding="utf-8"))
GOLDEN = ROOT / "tests" / "fixtures" / "cgw_golden.json"
WRITE = os.environ.get("REX_WRITE_GOLDEN") == "1"

_spec = importlib.util.spec_from_file_location("claude_cli_gateway_golden", ROOT / "scripts" / "claude_cli_gateway.py")
gw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gw)

_GOLD: dict = {}


def _golden() -> dict:
    if not _GOLD and GOLDEN.is_file():
        _GOLD.update(json.loads(GOLDEN.read_text(encoding="utf-8")))
    return _GOLD


def check(name: str, value) -> None:
    value = json.loads(json.dumps(value, default=repr))
    if WRITE:
        data = _golden()
        data[name] = value
        text = json.dumps(data, sort_keys=True, ensure_ascii=False, indent=0).replace("<", "\\u003c")
        GOLDEN.write_text(text + "\n", encoding="utf-8", newline="\n")
        return
    assert value == _golden()[name], name


def outcome(fn, *args, **kwargs):
    try:
        return {"ok": fn(*args, **kwargs)}
    except gw.GatewayError as exc:
        return {"gateway_error": [exc.status, exc.err_type, exc.message, exc.log_detail]}
    except gw.ProtocolError as exc:
        return {"protocol_error": str(exc)}


def mk_spec(d: dict):
    return gw.ToolSpec(d["tools"], d["choice"], d["forced"], d["parallel"])


def spec_json(spec) -> dict | None:
    if spec is None:
        return None
    return {"tools": spec.tools, "choice": spec.choice, "forced": spec.forced, "parallel": spec.parallel}


def variants(text: str) -> list[str]:
    return [text, "Sure, here it is.\n" + text, "```json\n" + text + "\n```", text + "\nDone.",
            "    " + text.replace("\n", "\n    "), "\n\n" + text + "\n\n", text + "\n```"]


def spec_variants(d: dict) -> list[dict]:
    out = [d, {**d, "choice": "auto", "forced": None}, {**d, "choice": "required", "forced": None},
           {**d, "parallel": not d["parallel"]}]
    if d["tools"]:
        out.append({**d, "choice": "forced", "forced": sorted(d["tools"])[0]})
    return out


def _interpret(result: dict, spec) -> dict:
    info: dict = {}
    got = outcome(gw.interpret_reply, result, spec, info)
    return {**got, "form": info.get("form")}


@pytest.mark.parametrize("i", range(len(CORPUS["interpret"])))
def test_interpret_reply_golden(i):
    case = CORPUS["interpret"][i]
    spec = mk_spec(case["spec"])
    got = [_interpret(case["result"], spec)]
    text = case["result"].get("text")
    if isinstance(text, str) and "structured" not in case["result"]:
        got += [_interpret({"text": v}, spec) for v in variants(text)[1:]]
        got += [_interpret({"text": text}, mk_spec(s)) for s in spec_variants(case["spec"])[1:]]
    check(f"interpret/{i}", got)


@pytest.mark.parametrize("i", range(len(CORPUS["interpret"])))
def test_reply_text_helpers_golden(i):
    case = CORPUS["interpret"][i]
    spec = mk_spec(case["spec"])
    text = str(case["result"].get("text") or "")
    got = []
    for v in variants(text):
        got.append({
            "wants_nudge": gw.wants_nudge(v),
            "attempted": gw.looks_like_attempted_call(v),
            "refusal": gw.looks_like_tool_refusal(v),
            "native_hint": gw.looks_like_native_call(v),
            "embedded": gw.has_embedded_envelope(v),
            "bare_json": gw.is_bare_json_answer(v, spec),
            "envelope": outcome(gw.parse_envelope, v),
            "salvage": gw.salvage_envelope(v),
            "native": outcome(gw.parse_native, v, spec),
            "inline": outcome(gw.parse_native_inline, v, spec),
            "scrub": gw.scrub_wrapper_residue(v),
        })
    check(f"helpers/{i}", got)


@pytest.mark.parametrize("i", range(len(CORPUS["render"])))
def test_render_tool_prompt_golden(i):
    case = CORPUS["render"][i]
    got = [outcome(gw.render_tool_prompt, case["messages"], mk_spec(s)) for s in spec_variants(case["spec"])]
    got.append(outcome(gw.flatten_messages, case["messages"]))
    check(f"render/{i}", got)


def test_render_prompt_size_limit_golden(monkeypatch):
    case = CORPUS["render"][0]
    # MAX_PROMPT_CHARS moved with render_tool_prompt into cgw.prompt (step 15); the old file had it at top level
    owner = getattr(gw, "prompt", gw)
    monkeypatch.setattr(owner, "MAX_PROMPT_CHARS", 500)
    check("render/limit", outcome(gw.render_tool_prompt, case["messages"], mk_spec(case["spec"])))


@pytest.mark.parametrize("i", range(len(CORPUS["flatten"])))
def test_flatten_messages_golden(i):
    check(f"flatten/{i}", outcome(gw.flatten_messages, CORPUS["flatten"][i]["messages"]))


@pytest.mark.parametrize("i", range(len(CORPUS["tool_spec"])))
def test_tool_spec_golden(i):
    req = CORPUS["tool_spec"][i]["req"]
    got = outcome(gw.tool_spec, req)
    if "ok" in got:
        got = {"ok": spec_json(got["ok"])}
    check(f"tool_spec/{i}", got)


_BUILD_NAMES = ("claude_bin", "model", "setting_sources", "safe_mode", "system_prompt", "json_schema")


@pytest.mark.parametrize("i", range(len(CORPUS["build_command"])))
def test_build_command_golden(i):
    case = CORPUS["build_command"][i]
    args, kwargs = case["args"][:2], dict(case["kwargs"])
    kwargs.update(zip(_BUILD_NAMES[2:], case["args"][2:]))
    check(f"build_command/{i}", gw.build_command(*args, **kwargs))


def test_build_command_flag_matrix_golden():
    got = []
    for bits in range(64):
        kw = {name: bool(bits & (1 << n)) for n, name in enumerate(("setting_sources", "safe_mode", "dont_ask",
                                                                     "no_slash"))}
        kw["system_prompt"] = gw.SYSTEM_PROMPT_LINE if bits & 16 else None
        kw["json_schema"] = gw.ENVELOPE_SCHEMA if bits & 32 else None
        got.append(gw.build_command(["py", "fake.py"] if bits % 3 else "claude", "sonnet", **kw))
    check("build_command/matrix", got)


def _schemas() -> list:
    out = []
    for case in CORPUS["interpret"] + CORPUS["render"]:
        for tool in case["spec"]["tools"].values():
            out.append(tool["parameters"])
    out += [{"type": ["integer", "null"]}, {"type": "number"}, {"enum": [1, True, "x", None]},
            {"type": "array", "items": {"type": "integer"}},
            {"type": "object", "properties": {"a": {"type": "object", "properties": {"b": {"type": "integer"}},
                                                    "required": ["b"], "additionalProperties": False}}}]
    return out


def _random_value(rng: random.Random, depth: int = 0):
    kind = rng.randrange(9 if depth < 3 else 6)
    if kind == 0:
        return rng.choice([None, True, False])
    if kind == 1:
        return rng.choice([0, 1, -3, 7, 2**40])
    if kind == 2:
        return rng.choice([1.0, 1.5, -2.0, 0.25])
    if kind in (3, 4, 5):
        return rng.choice(["", "read", "write", "list", "a.txt", "x" * 5, "pom.xml", "42"])
    if kind in (6, 7):
        keys = ["operation", "path", "content", "text", "depth", "a", "b", "names", "recursive", "zzz"]
        return {rng.choice(keys): _random_value(rng, depth + 1) for _ in range(rng.randrange(5))}
    return [_random_value(rng, depth + 1) for _ in range(rng.randrange(4))]


def test_check_args_and_coerce_random_golden():
    rng = random.Random(15)
    schemas = _schemas()
    got = []
    for _ in range(600):
        schema = rng.choice(schemas)
        value = _random_value(rng)
        if rng.random() < 0.5 and isinstance(schema, dict) and isinstance(schema.get("properties"), dict):
            value = {k: _random_value(rng, 1) for k in schema["properties"] if rng.random() < 0.8}
        problem = gw.check_args(value, schema)
        got.append([problem, None if problem else gw.coerce_integers(value, schema)])
    check("check_args/random", got)


def test_validate_envelope_random_golden():
    rng = random.Random(1515)
    specs = [mk_spec(s) for case in CORPUS["interpret"][:40] for s in spec_variants(case["spec"])]
    got = []
    for _ in range(400):
        spec = rng.choice(specs)
        names = sorted(spec.tools) + ["nope", ""]
        calls = []
        for _ in range(rng.randrange(4)):
            call = {"name": rng.choice(names), "arguments": _random_value(rng, 1)}
            if rng.random() < 0.2:
                call = {"type": "function", "function": {"name": call["name"],
                                                         "arguments": json.dumps(call["arguments"])}}
            if rng.random() < 0.1:
                call["extra"] = 1
            calls.append(call)
        env: dict = {}
        if rng.random() < 0.8:
            env["tool_calls"] = calls
        if rng.random() < 0.5:
            env["content"] = rng.choice(["", "note", 5, None])
        got.append(outcome(gw.validate_envelope, env, spec))
    check("validate/random", got)


TOOLS = {"echo": {"description": "Echo text.", "parameters": {
    "type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}}
LT = "<"
CALL = '{"tool_calls":[{"name":"echo","arguments":{"text":"hi"}}]}'
BROKEN_NATIVE = LT + "function_calls>\n" + LT + 'invoke name="echo">\n' + LT + 'parameter name="text">hi'
SCENARIOS = {
    "good": (["auto"], [CALL], [10]),
    "broken_then_good": (["auto"], ["{bad", CALL], [10, 10]),
    "broken_twice": (["auto"], ["{bad", "{worse"], [10, 10]),
    "broken_short_time": (["auto"], ["{bad"], [295]),
    "prose": (["auto"], ["The answer is 4."], [5]),
    "refusal_then_call": (["auto"], ["No such tool available: bash", CALL], [5, 5]),
    "refusal_then_prose": (["auto"], ["No such tool available: bash", "Still no."], [5, 5]),
    "refusal_then_error": (["auto"], ["No such tool available: bash", "ERR"], [5, 5]),
    "refusal_short_time": (["auto"], ["No such tool available: bash"], [295]),
    "attempted_then_call": (["auto"], [BROKEN_NATIVE, CALL], [5, 5]),
    "attempted_then_prose": (["auto"], [BROKEN_NATIVE, "Fine."], [5, 5]),
    "attempted_short_time": (["auto"], [BROKEN_NATIVE], [295]),
    "embedded_twice": (["auto"], ["Sure: " + CALL, "Sure: " + CALL], [5, 5]),
    "required_prose": (["required"], ["Sure, reading it now.", CALL], [5, 5]),
    "required_prose_twice": (["required"], ["Sure.", "Still sure."], [5, 5]),
    "broken_then_attempted": (["auto"], ["{bad", BROKEN_NATIVE], [5, 5]),
    "empty": (["auto"], ["", ""], [5, 5]),
    "error_first": (["auto"], ["ERR"], [5]),
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_run_tool_turn_golden(name):
    (choice,), replies, costs = SCENARIOS[name]
    now = [1000.0]
    seen = []

    def runner(prompt, model, binary, timeout, **kw):
        n = len(seen)
        seen.append([prompt, model, binary, timeout, kw])
        now[0] += costs[min(n, len(costs) - 1)]
        reply = replies[min(n, len(replies) - 1)]
        if reply == "ERR":
            raise gw.GatewayError(504, "claude CLI timed out after 9s", "timeout")
        return {"text": reply, "usage": {"input_tokens": 3 + n, "output_tokens": 2}}

    spec = gw.ToolSpec(TOOLS, choice)
    stats: dict = {}
    got = outcome(gw.run_tool_turn, runner, "PROMPT", "sonnet", "claude", 300, spec,
                  run_kw={"system_prompt": "S"}, stats=stats, clock=lambda: now[0])
    check(f"turn/{name}", {"outcome": got, "stats": stats, "calls": seen})


def test_small_helpers_golden():
    hosts = ["127.0.0.1", "localhost", "LOCALHOST:4000", "127.0.0.1:4000", "127.0.0.1:4001", "", None,
             "evil.com", " localhost "]
    tokens = [(None, None), ("Bearer x", None), ("Bearer x", "x"), ("Bearer y", "x"), ("x", "x"), (None, "x")]
    models = ["haiku", "sonnet", "opus", "claude-sonnet-4-6", "claude-sonnet-4-5[1m]", "claude-", "claude-a..b",
              "claude-x.", "gpt-4", "claude-a[1m]x", 5]
    usage = {"input_tokens": 3, "cache_read_input_tokens": 2, "cache_creation_input_tokens": 1,
             "output_tokens": 4, "flag": True}
    got = {
        "hosts": [gw.host_allowed(h, 4000) for h in hosts],
        "tokens": [gw.token_ok(h, t) for h, t in tokens],
        "models": [gw.valid_model(m) for m in models],
        "sum_usage": gw.sum_usage(usage, {"input_tokens": 1, "x": 2, "flag": 1}),
        "retry_prompt": gw.retry_prompt("P", "why"),
        "error_body": gw.error_body("m", "t"),
    }
    check("small", got)


def _mask(value):
    text = json.dumps(value)
    text = re.sub(r"chatcmpl-[0-9a-f]{32}", "chatcmpl-ID", text)
    text = re.sub(r"call_[0-9a-f]{24}", "call_ID", text)
    text = re.sub(r"\b\d{10}\b", "0", text)  # created timestamps
    return json.loads(text)


def test_response_bodies_golden():
    calls = gw.openai_tool_calls([("echo", {"text": "hi"}), ("echo", {"text": 1.5})])
    usage = {"input_tokens": 3, "output_tokens": 4}
    got = {
        "calls": calls,
        "body_text": gw.completion_body("hi", "sonnet", usage),
        "body_calls": gw.completion_body(None, "sonnet", usage, calls),
        "sse_text": [e.decode() for e in gw.sse_events("hi", "sonnet")],
        "sse_calls": [e.decode() for e in gw.sse_events(None, "sonnet", calls, {"prompt_tokens": 1})],
    }
    check("bodies", _mask(got))
