# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""``rexlib.cli.workflow``: scripted prompt sessions (help, tools, cost, a streamed answer, tool calls with
ask / always / deny / forbid, outward tools, Ctrl-C, EOF, errors, colours, keys never printed).

``input_fn`` feeds the lines (an exception class or instance in the feed is raised, as a terminal would), ``output``
collects everything, ``GatewayOptions.providers`` holds a ``FakeProvider``: no network, no terminal.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from typing import Any

import pytest

from rexlib import (ChatCompletionChunk, GatewayConfig, GatewayOptions, ProviderError, ToolPolicy, cli,
                    detect_container, function_tool)
from rexlib.testing import FakeProvider, reply, tool_call

MODELS = {"a": {"provider": "fake", "price": {"in": 3.0, "out": 15.0}},
          "b": {"provider": "fake", "price": {"in": 1.0, "out": 2.0}}}
CONFIG = GatewayConfig.from_dict({"models": MODELS, "classes": {"main": ["a"], "small": ["b"]}})
CALLED: list[dict[str, Any]] = []  # reset per test by the fixture below (the tools record their calls here)


@pytest.fixture(autouse=True)
def _fresh_calls():
    CALLED.clear()
    yield
    CALLED.clear()


@function_tool
def add(a: int, b: int) -> int:
    """Add two numbers."""
    CALLED.append({"add": (a, b)})
    return a + b


@function_tool
def fetch(url: str) -> str:
    """Fetch a page (an outward action)."""
    CALLED.append({"fetch": url})
    return "page"


def play(script: Sequence[Any], lines: Sequence[Any], *, interactive: bool = True, tools: Sequence[Any] = (add,),
         small: Sequence[Any] = (), **options: Any) -> tuple[int, str, dict[str, FakeProvider]]:
    """Run one session; returns (exit code, output, fakes by model id)."""
    out = io.StringIO()
    feed = iter(lines)
    fakes = {"a": FakeProvider(list(script)), "b": FakeProvider(list(small))}

    def input_fn(prompt: str) -> str:
        out.write(prompt)
        item = next(feed, EOFError)
        if isinstance(item, BaseException) or (isinstance(item, type) and issubclass(item, BaseException)):
            raise item
        if interactive:  # a terminal shows what was typed; the console echoes it otherwise
            out.write(item + "\n")
        return str(item)

    container = detect_container(channel="cli", interactive=interactive, mode="native", host_app="unknown")
    opts = cli.CliOptions(input_fn=input_fn, output=out, gateway_options=GatewayOptions(providers=fakes, env={}),
                          **options)
    code = cli.workflow(CONFIG, container, tools=list(tools), options=opts)
    return code, out.getvalue(), fakes


def _next_or_eof(feed: Any) -> str:
    item = next(feed, None)
    if item is None:
        raise EOFError
    return str(item)


def test_help_tools_and_quit():
    code, out, _ = play([], ["/help", "/tools", "/quit"], interactive=False)
    assert code == 0
    for command in ("/help", "/tools", "/cost", "/model [NAME], /class", "/reset", "/quit, /exit, /q"):
        assert command in out
    assert "add  [ask]  Add two numbers." in out
    assert "\033[" not in out, "no colours when not interactive"


def test_streamed_answer_and_cost():
    code, out, fakes = play(["Hello there, friend."], ["hi", "/cost", "/q"], interactive=False, policy={"*": "auto"})
    assert code == 0
    assert "rex › hi\nHello there, friend.\n" in out  # echoed line, then the streamed answer
    assert fakes["a"].requests[0].messages[-1] == {"role": "user", "content": "hi"}
    assert "main" in out and "small" in out and "this session" in out
    line = next(x for x in out.splitlines() if x.strip().startswith("main"))
    assert float(line.split("$")[1].split()[0]) > 0  # the answer was charged to the class
    assert "$0.0000 today" in next(x for x in out.splitlines() if x.strip().startswith("small"))


def test_streaming_goes_through_on_token_chunk_by_chunk():
    seen: list[str] = []
    chunks = [ChatCompletionChunk(id="x", model="a", choices=[{"index": 0, "delta": {"content": c},
                                                               "finish_reason": None}]) for c in ("ab", "cd")]
    chunks.append(ChatCompletionChunk(id="x", model="a", choices=[{"index": 0, "delta": {}, "finish_reason": "stop"}]))

    class Out(io.StringIO):
        def write(self, s: str) -> int:
            seen.append(s)
            return super().write(s)

    out = Out()
    feed = iter(["q?"])
    container = detect_container(channel="cli", interactive=False, mode="native", host_app="unknown")
    opts = cli.CliOptions(input_fn=lambda p: _next_or_eof(feed), output=out,
                          gateway_options=GatewayOptions(providers={"a": FakeProvider([chunks]),
                                                                    "b": FakeProvider([])}))
    assert cli.workflow(CONFIG, container, options=opts) == 0
    assert "ab" in seen and "cd" in seen  # written as they arrived, not as one block


def test_tool_call_asked_and_allowed_once():
    script = [reply(tool_calls=[tool_call("add", a=1, b=2)]), "It is 3."]
    code, out, fakes = play(script, ["1+2?", "y", "/quit"])
    assert "Permission needed: add:" in out and "Allow? [y] once  [a] always  [N] deny:" in out
    assert CALLED == [{"add": (1, 2)}]
    assert fakes["a"].requests[1].messages[-1]["content"] == "3"
    assert "It is 3." in out


def test_tool_call_denied_by_enter_and_eof():
    for answer in ("", EOFError):
        CALLED.clear()
        script = [reply(tool_calls=[tool_call("add", a=1, b=2)]), "Refused, fine."]
        code, out, fakes = play(script, ["1+2?", answer, "/quit"])
        assert code == 0 and CALLED == []
        assert "add: {\"a\": 1, \"b\": 2}: denied" in out and "Refused, fine." in out
        assert "denied" in fakes["a"].requests[1].messages[-1]["content"]


def test_always_lasts_for_the_session_and_reset_keeps_it():
    call = reply(tool_calls=[tool_call("add", a=1, b=2)])
    code, out, _ = play([call, "3", call, "3 again"], ["1+2?", "a", "/reset", "again", "/quit"])
    assert CALLED == [{"add": (1, 2)}, {"add": (1, 2)}]
    assert out.count("Permission needed") == 1


def test_policy_table_forbid_and_auto():
    script = [reply(tool_calls=[tool_call("add", a=1, b=2)]), "no"]
    _, out, _ = play(script, ["1+2?", "/quit"], policy={"add": "forbid"})
    assert CALLED == [] and "Permission needed" not in out and "denied (policy)" in out
    _, out, _ = play([reply(tool_calls=[tool_call("add", a=2, b=2)]), "4"], ["2+2?", "/tools", "/quit"],
                     policy={"add": "auto"})
    assert CALLED == [{"add": (2, 2)}] and "Permission needed" not in out and "[auto]" in out
    with pytest.raises(ValueError, match="policy\\['add'\\]"):
        play([], [], policy={"add": "sometimes"})


def test_tool_policy_decide_is_used_and_outward_always_asks():
    script = [reply(tool_calls=[tool_call("add", a=1, b=1), tool_call("fetch", url="https://example.org")]), "ok"]
    policy = ToolPolicy(decide=lambda call, args: "allow")
    _, out, _ = play(script, ["go", "y", "/tools", "/quit"], tools=(add, fetch), policy=policy,
                     outward=frozenset({"fetch"}))
    assert CALLED == [{"add": (1, 1)}, {"fetch": "https://example.org"}]
    assert out.count("Permission needed") == 1 and "Allow? [y] once  [N] deny:" in out  # no "always" offered
    assert "fetch  [policy, outward: always asks]" in out


def test_outward_attribute_and_always_is_refused_for_outward():
    fetch.outward = True  # type: ignore[attr-defined]
    try:
        call = reply(tool_calls=[tool_call("fetch", url="https://example.org")])
        _, out, _ = play([call, "one", call, "two"], ["go", "a", "again", "y", "/quit"], tools=(fetch,),
                         policy={"*": "auto"})
    finally:
        del fetch.outward  # type: ignore[attr-defined]
    # "a" is not offered for an outward tool and denies; the second call asks again and "y" allows it once
    assert out.count("Permission needed") == 2 and CALLED == [{"fetch": "https://example.org"}]


def test_not_interactive_denies_asks_without_a_question():
    script = [reply(tool_calls=[tool_call("add", a=1, b=2)]), "could not"]
    code, out, _ = play(script, ["1+2?", "/quit"], interactive=False)
    assert code == 0 and CALLED == [] and "Permission needed" not in out
    assert "nobody can answer here" in out


def test_ctrl_c_cancels_the_answer_and_a_second_quits():
    """Ctrl-C while the answer streams: raised in ``on_token`` (where the terminal's signal lands while writing)."""
    stream = [ChatCompletionChunk(id="x", model="a", choices=[{"index": 0, "delta": {"content": c},
                                                               "finish_reason": None}])
              for c in ("Once upon", " a time")]

    class Out(io.StringIO):
        pressed = False

        def write(self, s: str) -> int:
            if s == " a time" and not Out.pressed:
                Out.pressed = True
                raise KeyboardInterrupt
            return super().write(s)

    out = Out()
    feed = iter(["tell a story", "next", KeyboardInterrupt, KeyboardInterrupt])

    def input_fn(prompt: str) -> str:
        item = next(feed)
        if isinstance(item, type):
            raise item
        return str(item)

    fakes = {"a": FakeProvider([stream, "fresh"]), "b": FakeProvider([])}
    container = detect_container(channel="cli", interactive=False, mode="native", host_app="unknown")
    code = cli.workflow(CONFIG, container, options=cli.CliOptions(
        input_fn=input_fn, output=out, gateway_options=GatewayOptions(providers=fakes)))
    text = out.getvalue()
    assert code == 0
    assert "Once upon" in text and "cancelled" in text and "fresh" in text and " a time" not in text
    assert fakes["a"].abandoned == 1  # the stream was closed (a real HTTP response is released)
    assert [m["content"] for m in fakes["a"].requests[1].messages if m["role"] == "user"] == ["next"]
    assert text.count("Ctrl-C again to quit") == 1


def test_ctrl_c_right_after_a_cancelled_answer_quits():
    stream = [KeyboardInterrupt()]
    code, out, _ = play([stream], ["story", KeyboardInterrupt])
    assert code == 0 and "cancelled" in out and "Ctrl-C again to quit" not in out.split("cancelled")[1]


def test_a_line_disarms_ctrl_c_and_eof_quits():
    code, out, _ = play(["x"], [KeyboardInterrupt, "hello", KeyboardInterrupt])
    assert code == 0 and out.count("Ctrl-C again to quit") == 2  # quit only by the EOF at the end
    code, out, _ = play([], [EOFError])
    assert code == 0


def test_model_switch_and_unknown_command():
    code, out, fakes = play([], ["/model", "/class small", "hi", "/model nope", "/frob", "/q"], small=["from b"])
    assert "* main" in out and "small" in out and "class" in out and "model" in out
    assert "target: small" in out and "from b" in out and fakes["b"].requests
    assert "unknown target 'nope'" in out and "unknown command /frob" in out


def test_provider_error_is_one_line_and_the_turn_is_dropped():
    boom = ProviderError("upstream said no", kind="bad_request", status=400)
    code, out, fakes = play([boom, "second answer"], ["first", "second", "/q"], interactive=False)
    assert "Error: " in out and "upstream said no" in out and "Traceback" not in out
    users = [m["content"] for m in fakes["a"].requests[1].messages if m["role"] == "user"]
    assert users == ["second"]


def test_colours_only_when_interactive_and_system_prompt():
    _, out, fakes = play(["hi"], ["hello", "/frob", "/q"], system="Be brief.")
    assert "\033[90m" in out and "\033[31m" in out
    assert fakes["a"].requests[0].messages[0] == {"role": "system", "content": "Be brief."}


def test_a_key_is_never_printed():
    secret = "sk-test-0123456789abcdef"
    config = GatewayConfig.from_dict({"models": {"k": {"provider": "openai-compatible",
                                                       "base_url": "https://llm.invalid/v1", "key_env": "TEST_KEY"}},
                                      "classes": {"main": ["k"]}})
    out = io.StringIO()
    feed = iter(["hi", "/model", "/cost", "/tools", "/q"])
    boom = ProviderError("401 from upstream", kind="auth", status=401)
    container = detect_container(channel="cli", interactive=False, mode="native", host_app="unknown")
    opts = cli.CliOptions(input_fn=lambda p: next(feed), output=out, gateway_options=GatewayOptions(
        providers={"k": FakeProvider([boom])}, env={"TEST_KEY": secret}))
    assert cli.workflow(config, container, tools=[add], options=opts) == 0
    assert secret not in out.getvalue() and "Error:" in out.getvalue()


def test_missing_key_notice_names_the_variable_only():
    config = GatewayConfig.from_dict({"models": {"k": {"provider": "openai-compatible",
                                                       "base_url": "https://llm.invalid/v1", "key_env": "TEST_KEY"}},
                                      "classes": {"main": ["k"]}})
    out = io.StringIO()
    container = detect_container(channel="cli", interactive=False, mode="native", host_app="unknown")
    opts = cli.CliOptions(input_fn=lambda p: (_ for _ in ()).throw(EOFError), output=out,
                          gateway_options=GatewayOptions(env={}))
    assert cli.workflow(config, container, options=opts) == 0
    assert "note: " in out.getvalue() and "TEST_KEY" in out.getvalue()


def test_unknown_start_target_and_duplicate_tools_are_refused():
    with pytest.raises(ValueError, match="unknown target"):
        play([], [], target="nope")
    with pytest.raises(ValueError, match="two tools"):
        play([], [], tools=(add, add))
