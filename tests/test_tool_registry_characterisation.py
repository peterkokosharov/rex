# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Characterisation of the tool contract: ``ToolRegistry``, ``get_registry()``, ``ToolSchema``, ``Tool`` and
``ToolExecutor`` (rexlib design step S0). Step S3 moves them to ``rexlib/tools/`` and leaves ``get_registry()``
app-side as a shim; these tests pin today's behaviour, including the odd parts (schemas of factory tools are not
listed until the tool is loaded)."""

from __future__ import annotations

import threading
import time

import pytest

from ai_runtime_rex.core.tools import registry as registry_mod
from ai_runtime_rex.core.tools.base import Tool, ToolResult, ToolSchema
from ai_runtime_rex.core.tools.executor import ExecutorConfig, ToolExecutor
from ai_runtime_rex.core.tools.registry import ToolRegistry, get_registry


class Echo(Tool):
    def __init__(self, name="echo"):
        super().__init__(name, f"{name} tool", ToolSchema(name, f"{name} tool", {"type": "object"}))

    def execute(self, **kwargs):
        return kwargs


class Boom(Echo):
    def __init__(self, fails=1):
        super().__init__("boom")
        self.fails = fails
        self.calls = 0

    def execute(self, **kwargs):
        self.calls += 1
        if self.calls <= self.fails:
            raise ValueError(f"boom {self.calls}")
        return "ok"


def test_register_get_list_and_remove():
    reg = ToolRegistry()
    a, b = Echo("b_tool"), Echo("a_tool")
    reg.register(a)
    reg.register(b)
    assert reg.get("b_tool") is a and reg.get("missing") is None
    assert reg.list_tools() == ["a_tool", "b_tool"]  # sorted
    assert reg.has_tool("a_tool") and not reg.has_tool("missing")
    assert reg.remove("a_tool") is True and reg.remove("a_tool") is False
    assert reg.list_tools() == ["b_tool"]


def test_register_same_name_replaces():
    reg = ToolRegistry()
    first, second = Echo(), Echo()
    reg.register(first)
    reg.register(second)
    assert reg.get("echo") is second and reg.list_tools() == ["echo"]


def test_factory_is_lazy_and_called_once():
    reg = ToolRegistry()
    made = []
    reg.register_factory("lazy", lambda: made.append(1) or Echo("lazy"))
    assert reg.has_tool("lazy") and reg.list_tools() == ["lazy"] and made == []
    assert reg.get_schemas() == [] and reg.get_openai_schemas() == []  # unloaded factories have no schema yet
    tool = reg.get("lazy")
    assert reg.get("lazy") is tool and made == [1]
    assert [s.name for s in reg.get_schemas()] == ["lazy"]


def test_remove_drops_instance_and_factory():
    reg = ToolRegistry()
    reg.register_factory("lazy", lambda: Echo("lazy"))
    reg.get("lazy")
    assert reg.remove("lazy") is True
    assert not reg.has_tool("lazy") and reg.get("lazy") is None


def test_schemas_keep_registration_order():
    reg = ToolRegistry()
    for name in ("z", "a", "m"):
        reg.register(Echo(name))
    assert [s.name for s in reg.get_schemas()] == ["z", "a", "m"]
    assert reg.get_openai_schemas()[0] == {
        "type": "function", "function": {"name": "z", "description": "z tool", "parameters": {"type": "object"}}}


def test_get_registry_is_one_lazy_global(monkeypatch):
    monkeypatch.setattr(registry_mod, "_registry", None)
    first = get_registry()
    assert isinstance(first, ToolRegistry) and get_registry() is first and registry_mod._registry is first


def test_tool_schema_and_describe():
    assert ToolSchema("n", "d").to_openai() == {"type": "function",
                                                "function": {"name": "n", "description": "d", "parameters": {}}}
    tool = Echo()
    assert tool.to_openai() == tool.schema.to_openai()
    summary, detail = tool.describe({"q": 1, "_role": "r", "_agent_id": "a"})   # only the app's keys are left out
    assert summary == 'echo: {"q": 1}' and detail == '{\n  "q": 1\n}'
    summary, detail = tool.describe({"q": 1, "_internal": 2})                  # a model-supplied "_" key is shown (round 12)
    assert summary == 'echo: {"q": 1, "_internal": 2}'
    with pytest.raises(TypeError):
        Tool("x", "y", ToolSchema("x", "y"))  # abstract


def test_executor_success_and_callbacks():
    seen = []
    result = ToolExecutor().execute(Echo(), {"a": 1}, on_start=lambda n, a: seen.append(("start", n, a)),
                                    on_end=lambda r: seen.append(("end", r)))
    assert result == ToolResult(tool_name="echo", success=True, result={"a": 1})
    assert seen == [("start", "echo", {"a": 1}), ("end", result)]


def test_executor_error_without_retry_by_default():
    tool = Boom(fails=1)
    result = ToolExecutor().execute(tool, {})
    assert result == ToolResult(tool_name="boom", success=False, error="boom 1") and tool.calls == 1


def test_executor_retries_when_configured():
    tool = Boom(fails=2)
    result = ToolExecutor(ExecutorConfig(max_retries=2)).execute(tool, {})
    assert result.success and result.result == "ok" and tool.calls == 3


def test_executor_timeout_is_reported_but_waits_for_the_tool():
    """Today the ``with ThreadPoolExecutor`` block joins the worker, so a timed-out call still blocks until the
    tool returns; only the result says "timed out". rexlib's ToolPolicy timeout must decide this on purpose."""
    done = threading.Event()

    class Slow(Echo):
        def execute(self, **kwargs):
            time.sleep(0.3)
            done.set()
            return "late"

    start = time.monotonic()
    result = ToolExecutor().execute(Slow("slow"), {}, timeout=0.05)
    assert result == ToolResult(tool_name="slow", success=False, error="Tool slow timed out after 0.05s")
    assert done.is_set() and time.monotonic() - start >= 0.25
