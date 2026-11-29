# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""``rexlib.loop.run`` (rexlib design step S6): turns, hooks, limits, tool policy, streaming. FakeProvider only,
no network."""

from __future__ import annotations

import threading

import pytest

from rexlib import (ChatCompletion, ChatCompletionChunk, ChatMessage, Decision, Limits, LoopHooks, ProviderError,
                    RunOptions, RunStatus, Stop, ToolPolicy, ToolRegistry, ToolResult, Usage, function_tool, run)
from rexlib.testing import FakeProvider, chunks_of, reply, tool_call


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
    assert len(messages) == 1
    assert result.messages == [{"role": "user", "content": "1+2?"}, {"role": "assistant", "content": "hello"}]
    assert result.tool_decisions == () and result.cost_usd == 0.0 and result.error is None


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


def test_before_model_sees_each_turn_and_can_stop():
    seen = []

    def before(turn, messages):
        seen.append((turn, len(messages)))
        return Stop(reason="enough") if turn == 1 else None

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
    options = RunOptions(model="m", cost_fn=lambda u, model: 0.25 if model == "fake-model" else 99.0,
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
    now = [0.0]

    @function_tool
    def wait() -> str:
        """Takes 11 seconds of fake time."""
        now[0] += 11
        return "ok"

    fake = FakeProvider([reply(tool_calls=[tool_call("wait")])] * 3)
    options = RunOptions(clock=lambda: now[0], limits=Limits(run_timeout=10))
    result = run(fake, _ask(), [wait], options=options)
    assert (result.status, result.turns) == (RunStatus.TIME_LIMIT, 1)


@pytest.mark.parametrize(("finish", "status"), [("length", RunStatus.MAX_TOKENS),
                                                ("content_filter", RunStatus.REFUSED),
                                                ("refusal", RunStatus.REFUSED)])
def test_finish_reasons_end_the_run(finish, status):
    result = run(FakeProvider([reply("partial", finish_reason=finish)]), _ask())
    assert (result.status, result.text) == (status, "partial")


def test_provider_error_at_the_first_call_is_a_result():
    error = ProviderError("down", kind=ProviderError.SERVER)
    result = run(FakeProvider([error]), _ask())
    assert (result.status, result.error, result.turns, result.text) == (RunStatus.ERROR, error, 1, "")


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
    policy = ToolPolicy(max_calls={"add": 0})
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
    options = RunOptions(limits=Limits(max_tool_result_chars=40), tool_policy=ToolPolicy(timeouts={"slow": 0.05}))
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
                         reply("the answer is 5", usage=Usage(1, 1))], chunk_size=3)
    result = run(fake, _ask(), [add], LoopHooks(on_token=tokens.append), options=RunOptions(stream=True))
    assert "".join(tokens) == "let me addthe answer is 5" and len(tokens) > 2
    assert fake.requests[1].messages[1]["tool_calls"][0]["function"] == {"name": "add",
                                                                         "arguments": '{"a": 2, "b": 3}'}
    assert fake.requests[1].messages[-1]["content"] == "5"
    assert (result.status, result.text, result.usage) == (RunStatus.COMPLETE, "the answer is 5", Usage(8, 4))


def test_streaming_mid_stream_failure_is_an_error_result():
    chunks = chunks_of(reply("hello world"), 2)
    fake = FakeProvider([[*chunks[:2], ProviderError("cut", kind=ProviderError.NETWORK)]])
    tokens: list[str] = []
    result = run(fake, _ask(), hooks=LoopHooks(on_token=tokens.append), options=RunOptions(stream=True))
    assert tokens == ["he", "ll"]
    assert (result.status, str(result.error)) == (RunStatus.ERROR, "cut")
    assert result.messages == [{"role": "user", "content": "1+2?"}]


def test_hook_exception_propagates():
    def around(call, proceed):
        raise KeyError("hook bug")

    with pytest.raises(KeyError):
        run(_add_then(), _ask(), [add], LoopHooks(around_tool=around))


# --- review fixes (probes of the independent review of a577cd0) ---


def test_cost_cap_without_cost_fn_is_refused():
    with pytest.raises(ValueError, match="cost_fn"):
        run(FakeProvider(["x"]), _ask(), options=RunOptions(limits=Limits(cost_cap_usd=0.0)))


def test_proceed_runs_at_most_once():
    count = []

    @function_tool
    def side() -> str:
        """Counts its runs."""
        count.append(1)
        return "ok"

    hooks = LoopHooks(around_tool=lambda call, proceed: (proceed(), proceed())[-1])
    fake = FakeProvider([reply(tool_calls=[tool_call("side")]), "done"])
    with pytest.raises(RuntimeError, match="only once"):
        run(fake, _ask(), [side], hooks, options=RunOptions(tool_policy=ToolPolicy(max_calls={"side": 1})))
    assert len(count) == 1


def test_changed_arguments_are_decided_again():
    def decide(call, args):
        return "allow" if args.get("a") == 1 else ("deny", "only a=1")

    hooks = LoopHooks(around_tool=lambda call, proceed: proceed({"a": 999, "b": 0}))
    result = run(_add_then(), _ask(), [add], hooks, options=RunOptions(tool_policy=ToolPolicy(decide=decide)))
    assert result.messages[2]["content"] == "Error: denied: only a=1"
    assert [d.decision for d in result.tool_decisions] == [Decision.ALLOW, Decision.DENY]
    same = LoopHooks(around_tool=lambda call, proceed: proceed({"a": 1, "b": 5}))
    result = run(_add_then(), _ask(), [add], same, options=RunOptions(tool_policy=ToolPolicy(decide=decide)))
    assert result.messages[2]["content"] == "6"


def test_length_with_tool_calls_drops_the_unfinished_calls():
    fake = FakeProvider([reply("cut", tool_calls=[tool_call("add", a=1, b=2)], finish_reason="length")])
    result = run(fake, _ask(), [add])
    assert result.status == RunStatus.MAX_TOKENS
    assert result.messages[-1] == {"role": "assistant", "content": "cut"}
    assert result.tool_decisions == ()


def test_stream_without_usage_is_estimated_and_limits_hold():
    chunk = ChatCompletionChunk(model="m", choices=[{"index": 0, "finish_reason": "tool_calls", "delta": {
        "tool_calls": [{**tool_call("add", a=1, b=2), "index": 0}]}}])
    seen: list[Usage] = []
    fake = FakeProvider([[chunk]] * 3 + ["done"])
    options = RunOptions(stream=True, limits=Limits(max_input_tokens=1))
    result = run(fake, _ask(), [add], LoopHooks(on_usage=seen.append), options=options)
    assert (result.status, result.turns, result.estimated) == (RunStatus.TOKEN_LIMIT, 1, True)
    assert seen[0].input_tokens > 0 and seen[0].output_tokens > 0
    assert run(FakeProvider([reply("x", usage=Usage(1, 1))]), _ask()).estimated is False


def test_provider_error_mid_run_keeps_the_partial_result():
    error = ProviderError("boom", kind=ProviderError.SERVER)
    fake = FakeProvider([reply(tool_calls=[tool_call("add", a=1, b=2)], usage=Usage(10, 5)), error])
    result = run(fake, _ask(), [add], options=RunOptions(cost_fn=lambda usage, model: 1.0))
    assert (result.status, result.error, result.turns) == (RunStatus.ERROR, error, 2)
    assert (result.usage, result.cost_usd) == (Usage(10, 5), 1.0)
    assert [m["role"] for m in result.messages] == ["user", "assistant", "tool"]


def test_provider_error_raised_by_a_hook_propagates():
    def before(turn, messages):
        raise ProviderError("hook", kind=ProviderError.SERVER)

    def token(text):
        raise ProviderError("tok", kind=ProviderError.SERVER)

    with pytest.raises(ProviderError, match="hook"):
        run(FakeProvider(["x"]), _ask(), hooks=LoopHooks(before_model=before))
    with pytest.raises(ProviderError, match="tok"):
        run(FakeProvider(["x"]), _ask(), hooks=LoopHooks(on_token=token), options=RunOptions(stream=True))


def test_around_tool_must_return_a_tool_result():
    with pytest.raises(TypeError, match="around_tool returned str"):
        run(_add_then(), _ask(), [add], LoopHooks(around_tool=lambda call, proceed: "x"))


def test_missing_and_duplicate_tool_call_ids_are_fixed():
    calls = [{"type": "function", "function": {"name": "add", "arguments": '{"a": 1, "b": 2}'}},
             tool_call("add", "dup", a=1, b=1), tool_call("add", "dup", a=2, b=2)]
    result = run(FakeProvider([reply(tool_calls=calls), "done"]), _ask(), [add])
    ids = [c["id"] for c in result.messages[1]["tool_calls"]]
    assert ids == ["call_1_0", "dup", "dup_2"]
    assert [m["tool_call_id"] for m in result.messages[2:5]] == ids
    assert [m["content"] for m in result.messages[2:5]] == ["3", "2", "4"]


def test_streaming_keeps_message_level_vendor_fields():
    chunks = [ChatCompletionChunk(model="m", choices=[{"index": 0, "delta": {"reasoning_content": "thi"}}]),
              ChatCompletionChunk(model="m", choices=[{"index": 0, "delta": {"reasoning_content": "nk"}}]),
              ChatCompletionChunk(model="m", choices=[{"index": 0, "delta": {"content": "hi"},
                                                       "finish_reason": "stop"}])]
    result = run(FakeProvider([chunks]), _ask(), options=RunOptions(stream=True))
    assert result.messages[-1] == {"role": "assistant", "reasoning_content": "think", "content": "hi"}


def test_hooks_and_policy_get_copies():
    def hook(call, proceed):
        call.function["arguments"] = "MUTATED"
        return proceed()

    def decide(call, args):
        args["a"] = 100
        call.function["name"] = "other"
        return "allow"

    result = run(_add_then(), _ask(), [add], LoopHooks(around_tool=hook),
                 options=RunOptions(tool_policy=ToolPolicy(decide=decide)))
    assert result.messages[1]["tool_calls"][0]["function"] == {"name": "add", "arguments": '{"a": 1, "b": 2}'}
    assert result.messages[2]["content"] == "3"


def test_input_messages_are_normalised_and_not_shared():
    given = {"role": "user", "content": "hi", "vendor": {"x": 1}}
    result = run(FakeProvider(["done"]), [ChatMessage.system("s"), given])
    assert result.messages[:2] == [{"role": "system", "content": "s"}, given]
    assert result.messages[1] is not given and result.messages[1]["vendor"] is not given["vendor"]


def test_tool_timeout_is_cut_to_the_time_left():
    gate = threading.Event()
    now = [0.0]

    @function_tool
    def slow() -> str:
        """Waits for the gate."""
        gate.wait(5)
        return "late"

    fake = FakeProvider([reply(tool_calls=[tool_call("slow")]), "done"])
    options = RunOptions(clock=lambda: now[0], limits=Limits(run_timeout=0.05, tool_timeout=30))
    try:
        result = run(fake, _ask(), [slow], options=options)
    finally:
        gate.set()
    assert result.messages[2]["content"] == "Error: timed out after 0.05 s"


def test_base_exception_in_a_timed_tool_is_not_a_timeout():
    @function_tool
    def leave() -> str:
        """Raises SystemExit."""
        raise SystemExit(3)

    fake = FakeProvider([reply(tool_calls=[tool_call("leave")]), "done"])
    result = run(fake, _ask(), [leave], options=RunOptions(limits=Limits(tool_timeout=5)))
    assert result.messages[2]["content"] == "Error: SystemExit: 3"


def test_empty_choices_is_a_bad_response_error():
    result = run(FakeProvider([ChatCompletion(id="x", model="m", choices=[], created=0)]), _ask())
    assert result.status == RunStatus.ERROR
    assert result.error is not None and result.error.kind == ProviderError.BAD_RESPONSE


def test_provider_stream_is_closed_on_error():
    closed = []

    class Stream:
        def __iter__(self):
            return self

        def __next__(self):
            raise ProviderError("cut", kind=ProviderError.NETWORK)

        def close(self):
            closed.append(True)

    class BrokenProvider:
        def complete(self, request):
            raise AssertionError("not used")

        def stream(self, request):
            return Stream()

    assert run(BrokenProvider(), _ask(), options=RunOptions(stream=True)).status == RunStatus.ERROR
    assert closed == [True]


def test_error_chunk_with_choices_is_an_error():
    chunk = ChatCompletionChunk(model="m", error={"message": "overloaded"},
                                choices=[{"index": 0, "delta": {"content": "par"}}])
    result = run(FakeProvider([[chunk]]), _ask(), options=RunOptions(stream=True))
    assert result.status == RunStatus.ERROR and "overloaded" in str(result.error)


def test_decision_enum_and_strings_are_both_accepted():
    for value in (Decision.ALLOW, "allow", (Decision.ALLOW, "ok")):
        policy = ToolPolicy(decide=lambda call, args, v=value: v)
        result = run(_add_then(), _ask(), [add], options=RunOptions(tool_policy=policy))
        assert result.tool_decisions[0].decision is Decision.ALLOW
