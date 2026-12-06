# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Opus review 2026-11-30 #2 and #3: SIGINT handler only around run(); a stalled endpoint cannot hold Ctrl+C."""

from __future__ import annotations

import signal
import threading
import time

from ai_runtime_rex.core.agent.loop import AgentLoop
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.llm.client import ChatCompletionChunk

BASE = {"liteLLM": {"base_url": "http://d:4000", "api_key": "k", "model": "m"}, "cli": {"unsafe_local_tools": True}}


class _Sess:
    session_id = "s"

    def append(self, *a, **k):
        pass


class _Hooks:
    def trigger(self, *a, **k):
        pass


def _loop(llm):
    return AgentLoop(Config(dict(BASE)), llm_client=llm, tools=[], session_manager=_Sess(), hook_engine=_Hooks(),
                     quiet=True)


class _Quick:
    default_model = "m"
    seen: list = []

    def chat_completion(self, **kw):
        return iter([ChatCompletionChunk(choices=[{"delta": {"content": "hi"}, "finish_reason": "stop"}])])


class _Stalled:
    """The endpoint accepts the request and then sends nothing (blocks like a socket read)."""
    default_model = "m"

    def __init__(self):
        self.release = threading.Event()

    def chat_completion(self, **kw):
        def gen():
            self.release.wait(30)
            return
            yield  # pragma: no cover
        return gen()


def test_sigint_handler_only_during_run():
    before = signal.getsignal(signal.SIGINT)
    loop = _loop(_Quick())
    assert signal.getsignal(signal.SIGINT) is before  # not installed at construction
    inside = []
    loop.on_token = lambda t: inside.append(signal.getsignal(signal.SIGINT))
    assert loop.run("q") == "hi"
    assert inside and inside[0] == loop._handle_interrupt  # active while the request runs
    assert signal.getsignal(signal.SIGINT) is before       # back to default after the chat


def test_ctrl_c_after_chat_raises_keyboardinterrupt_again():
    loop = _loop(_Quick())
    loop.run("q")
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
    try:
        signal.raise_signal(signal.SIGINT)
    except KeyboardInterrupt:
        return
    raise AssertionError("Ctrl+C at the prompt / for ! commands must raise KeyboardInterrupt again")


def test_stalled_endpoint_stops_on_first_interrupt():
    llm = _Stalled()
    loop = _loop(llm)
    threading.Timer(0.3, loop.interrupt).start()
    t0 = time.monotonic()
    out = loop.run("q")
    llm.release.set()
    assert time.monotonic() - t0 < 5
    assert "Interrupted" in out


def test_second_ctrl_c_aborts_the_turn():
    """Two presses while the request runs: the second raises KeyboardInterrupt, run() ends the turn cleanly."""
    raised = []
    loop = _loop(_Quick())

    def presses():
        loop._handle_interrupt(signal.SIGINT, None)  # first: asks the request to stop
        try:
            loop._handle_interrupt(signal.SIGINT, None)  # second: aborts at once
        except KeyboardInterrupt:
            raised.append(True)
            raise

    loop._get_llm_response = presses
    out = loop.run("q")
    assert raised and "Interrupted" in out
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
