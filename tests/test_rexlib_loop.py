# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""``rexlib.loop.run`` (rexlib design step S6): turns, hooks, limits, tool policy, streaming. FakeProvider only,
no network."""

from __future__ import annotations

import threading

import pytest

from rexlib import (ChatMessage, Limits, LoopHooks, ProviderError, RunOptions, RunStatus, Stop, ToolPolicy,
                    ToolRegistry, ToolResult, Usage, function_tool, run)
from rexlib.testing import FakeProvider, reply, tool_call


@function_tool
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b


@function_tool
def boom() -> str:
    """Always fails."""
    raise OSError("disk on fire")


def _ask(text: str = "1+2?") -> list[ChatMessage]:
    return [ChatMessage.user(text)]


def _add_then(answer: str = "3", **reply_kw) -> FakeProvider:
    return FakeProvider([reply(tool_calls=[tool_call("add", a=1, b=2)], **reply_kw), answer])


def test_plain_answer_completes_and_leaves_input_alone():
    messages = _ask()
    result = run(FakeProvider(["hello"]), messages)
    assert (result.status, result.text, result.turns) == (RunStatus.COMPLETE, "hello", 1)
    assert len(messages) == 1 and result.messages[0] is messages[0]
    assert result.messages[1] == {"role": "assistant", "content": "hello"}
    assert result.tool_decisions == () and result.cost_usd == 0.0


def test_tool_round_trip_sends_schema_and_result():
    fake = _add_then()
    result = run(fake, _ask(), [add])
    assert (result.status, result.text, result.turns) == (RunStatus.COMPLETE, "3", 2)
    assert fake.requests[0].tools == [add.to_openai()]
    tool_msg = fake.requests[1].messages[-1]
    assert tool_msg == {"role": "tool", "tool_call_id": "call_add", "content": "3"}
    assert [(d.tool, d.decision) for d in result.tool_decisions] == [("add", "allow")]


def test_registry_is_accepted_and_options_reach_the_request():
    registry = ToolRegistry()
    registry.register(add)
    fake = _add_then()
    run(fake, _ask(), registry, options=RunOptions(model="m1", limits=Limits(max_output_tokens_per_call=99)))
    assert fake.requests[0].tools == [add.to_openai()]
    assert (fake.requests[0].model, fake.requests[0].max_tokens) == ("m1", 99)


def test_vendor_fields_of_the_assistant_message_go_back_unchanged():
    call = {**tool_call("add", a=1, b=2), "extra_content": {"google": {"thought_signature": "sig"}}}
    fake = FakeProvider([reply(tool_calls=[call]), "3"])
    run(fake, _ask(), [add])
    assert fake.requests[1].messages[1]["tool_calls"][0]["extra_content"] == {"google": {"thought_signature": "sig"}}


def test_before_model_sees_each_step_and_can_stop():
    seen = []

    def before(step, messages):
        seen.append((step, len(messages)))
        return Stop(reason="enough") if step == 1 else None

    result = run(_add_then(), _ask(), [add], LoopHooks(before_model=before))
    assert seen == [(0, 1), (1, 3)]
    assert (result.status, result.reason, result.turns) == (RunStatus.STOPPED, "enough", 1)


def test_turn_limit():
    fake = FakeProvider([reply(tool_calls=[tool_call("add", a=1, b=1)])] * 5)
    result = run(fake, _ask(), [add], options=RunOptions(limits=Limits(max_turns=2)))
    assert (result.status, result.turns) == (RunStatus.TURN_LIMIT, 2)
    assert result.messages[-1]["role"] == "tool"  # the last calls were answered before the stop


def test_usage_cost_and_cost_cap():
    seen: list[Usage] = []
    usage = Usage(input_tokens=10, output_tokens=5, cache_read_tokens=3, cache_write_tokens=2)
    fake = FakeProvider([reply(tool_calls=[tool_call("add", a=1, b=1)], usage=usage)] * 3)
    options = RunOptions(model="m", cost=lambda u, model: 0.25 if model == "fake-model" else 99.0,
                         limits=Limits(cost_cap_usd=0.5))
    result = run(fake, _ask(), [add], LoopHooks(on_usage=seen.append), options=options)
    assert (result.status, result.turns, result.cost_usd) == (RunStatus.COST_LIMIT, 2, 0.5)
    assert seen == [usage, usage]
    assert result.usage == Usage(20, 10, 6, 4)


def test_token_limit_counts_the_whole_prompt():
    usage = Usage(input_tokens=40, cache_read_tokens=60)
    fake = FakeProvider([reply(tool_calls=[tool_call("add", a=1, b=1)], usage=usage)] * 3)
    result = run(fake, _ask(), [add], options=RunOptions(limits=Limits(max_input_tokens=100)))
    assert (result.status, result.turns) == (RunStatus.TOKEN_LIMIT, 1)


def test_time_limit_uses_the_clock():
    ticks = iter([0.0, 1.0, 11.0])
    fake = FakeProvider([reply(tool_calls=[tool_call("add", a=1, b=1)])] * 3)
    options = RunOptions(clock=lambda: next(ticks), limits=Limits(question_timeout=10))
    result = run(fake, _ask(), [add], options=options)
    assert (result.status, result.turns) == (RunStatus.TIME_LIMIT, 1)


@pytest.mark.parametrize(("finish", "status"), [("length", RunStatus.MAX_TOKENS),
                                                ("content_filter", RunStatus.REFUSED),
                                                ("refusal", RunStatus.REFUSED)])
def test_finish_reasons_end_the_run(finish, status):
    result = run(FakeProvider([reply("partial", finish_reason=finish)]), _ask())
    assert (result.status, result.text) == (status, "partial")


def test_provider_error_propagates():
    with pytest.raises(ProviderError):
        run(FakeProvider([ProviderError("down", kind=ProviderError.SERVER)]), _ask())


@pytest.mark.parametrize(("decide", "ask", "decision", "content"), [
    (lambda call, args: "allow", None, "allow", "3"),
    (lambda call, args: ("deny", "role reader"), None, "deny", "Error: denied: role reader"),
    (lambda call, args: "ask", lambda call, args: True, "allow", "3"),
    (lambda call, args: "ask", lambda call, args: False, "deny", "Error: denied: refused when asked"),
    (lambda call, args: "ask", None, "deny", "Error: denied: needs approval and no one can be asked"),
])
def test_policy_decide_and_ask(decide, ask, decision, content):
    fake = _add_then()
    result = run(fake, _ask(), [add], options=RunOptions(tool_policy=ToolPolicy(decide=decide, ask=ask)))
    assert result.tool_decisions[0].decision == decision
    assert fake.requests[1].messages[-1]["content"] == content


def test_policy_gets_the_call_and_parsed_arguments():
    seen = []
    policy = ToolPolicy(decide=lambda call, args: seen.append((call.id, args)) or "allow")
    run(_add_then(), _ask(), [add], options=RunOptions(tool_policy=policy))
    assert seen == [("call_add", {"a": 1, "b": 2})]


def test_policy_with_an_unknown_decision_is_an_error():
    with pytest.raises(ValueError, match="expected 'allow', 'ask' or 'deny'"):
        run(_add_then(), _ask(), [add], options=RunOptions(tool_policy=ToolPolicy(decide=lambda c, a: "maybe")))


def test_enabled_filters_schemas_and_calls():
    fake = _add_then()
    result = run(fake, _ask(), [add, boom], options=RunOptions(tool_policy=ToolPolicy(enabled=frozenset({"boom"}))))
    assert fake.requests[0].tools == [boom.to_openai()]
    assert result.tool_decisions[0].reason == "tool 'add' is not enabled"


def test_call_caps_unknown_tools_and_bad_arguments():
    calls = [tool_call("add", "c1", a=1, b=1), tool_call("add", "c2", a=2, b=2), tool_call("nope", "c3"),
             {"id": "c4", "type": "function", "function": {"name": "add", "arguments": "{oops"}}]
    fake = FakeProvider([reply(tool_calls=calls), "done"])
    result = run(fake, _ask(), [add], options=RunOptions(limits=Limits(max_calls_per_tool=1)))
    reasons = [(d.call_id, d.decision, d.reason.split(" (")[0]) for d in result.tool_decisions]
    assert reasons == [("c1", "allow", ""), ("c2", "deny", "call limit of 'add' reached"),
                       ("c3", "deny", "unknown tool 'nope'"), ("c4", "deny", "arguments are not valid JSON")]
    assert [m["tool_call_id"] for m in fake.requests[1].messages[2:]] == ["c1", "c2", "c3", "c4"]
    policy = ToolPolicy(calls={"add": 0})
    assert run(_add_then(), _ask(), [add], options=RunOptions(tool_policy=policy)).tool_decisions[0].decision == "deny"


def test_around_tool_logs_changes_arguments_and_refuses():
    log = []

    def around(call, proceed):
        log.append(call.function["name"])
        if call.id == "c2":
            return ToolResult(tool_name="add", success=False, error="audit says no")
        return proceed({"a": 10, "b": 20})

    fake = FakeProvider([reply(tool_calls=[tool_call("add", "c1", a=1, b=2), tool_call("add", "c2", a=0, b=0)]),
                         "ok"])
    run(fake, _ask(), [add], LoopHooks(around_tool=around))
    assert log == ["add", "add"]
    assert [m["content"] for m in fake.requests[1].messages[2:]] == ["30", "Error: audit says no"]


def test_tool_exception_timeout_and_truncation():
    gate = threading.Event()

    @function_tool
    def slow() -> str:
        """Waits."""
        gate.wait(5)
        return "late"

    @function_tool
    def big() -> str:
        """Long text."""
        return "x" * 100

    calls = [tool_call("boom"), tool_call("slow"), tool_call("big")]
    fake = FakeProvider([reply(tool_calls=calls), "ok"])
    options = RunOptions(limits=Limits(max_tool_result_chars=40), tool_policy=ToolPolicy(timeout={"slow": 0.05}))
    try:
        run(fake, _ask(), [boom, slow, big], options=options)
    finally:
        gate.set()
    contents = [m["content"] for m in fake.requests[1].messages[2:]]
    assert contents[0] == "Error: OSError: disk on fire"
    assert contents[1].startswith("Error: timed out after 0.05 s")
    assert contents[2] == "x" * 40 + "\n[truncated 60 chars]"


def test_tools_run_concurrently_and_results_keep_call_order():
    barrier = threading.Barrier(2, timeout=5)

    @function_tool
    def meet(n: int) -> int:
        """Both calls must be running at the same time to pass the barrier."""
        barrier.wait()
        return n

    fake = FakeProvider([reply(tool_calls=[tool_call("meet", "c1", n=1), tool_call("meet", "c2", n=2)]), "ok"])
    run(fake, _ask(), [meet], options=RunOptions(limits=Limits(max_concurrent_tools=2)))
    assert [m["content"] for m in fake.requests[1].messages[2:]] == ["1", "2"]


def test_streaming_feeds_on_token_and_tool_calls():
    tokens: list[str] = []
    usage = Usage(input_tokens=7, output_tokens=3)
    fake = FakeProvider([reply("let me add", tool_calls=[tool_call("add", a=2, b=3)], usage=usage),
                         "the answer is 5"], chunk_size=3)
    result = run(fake, _ask(), [add], LoopHooks(on_token=tokens.append), options=RunOptions(stream=True))
    assert "".join(tokens) == "let me addthe answer is 5" and len(tokens) > 2
    assert fake.requests[1].messages[1]["tool_calls"][0]["function"] == {"name": "add",
                                                                         "arguments": '{"a": 2, "b": 3}'}
    assert fake.requests[1].messages[-1]["content"] == "5"
    assert (result.status, result.text, result.usage) == (RunStatus.COMPLETE, "the answer is 5", usage)


def test_streaming_mid_stream_failure_raises():
    from rexlib.testing import chunks_of

    chunks = chunks_of(reply("hello world"), 2)
    fake = FakeProvider([[*chunks[:2], ProviderError("cut", kind=ProviderError.NETWORK)]])
    tokens: list[str] = []
    with pytest.raises(ProviderError, match="cut"):
        run(fake, _ask(), hooks=LoopHooks(on_token=tokens.append), options=RunOptions(stream=True))
    assert tokens == ["he", "ll"]


def test_hook_exception_propagates():
    def around(call, proceed):
        raise KeyError("hook bug")

    with pytest.raises(KeyError):
        run(_add_then(), _ask(), [add], LoopHooks(around_tool=around))
