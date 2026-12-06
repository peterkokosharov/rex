# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""``rexlib.tools`` after step S3: the moved contract is the same object at both paths, the registry has no
global in rexlib, and ``function_tool`` builds schemas from typed signatures."""

from __future__ import annotations

import typing
from typing import Literal

import pytest

import rexlib
from rexlib.tools import FunctionTool, Tool, ToolRegistry, ToolResult, ToolSchema, function_tool
from rexlib.tools import executor as rex_executor
from rexlib.tools import registry as rex_registry


def test_old_paths_serve_the_same_objects():
    from ai_runtime_rex.core import tools as core_tools
    from ai_runtime_rex.core.tools import base, executor, registry

    assert base.Tool is Tool and base.ToolSchema is ToolSchema and base.ToolResult is ToolResult
    assert registry.ToolRegistry is ToolRegistry and core_tools.ToolRegistry is ToolRegistry
    assert executor.ToolExecutor is rex_executor.ToolExecutor and core_tools.ToolExecutor is executor.ToolExecutor
    assert isinstance(registry.get_registry(), ToolRegistry)


def test_rexlib_registry_module_has_no_global():
    assert not hasattr(rex_registry, "get_registry") and not hasattr(rex_registry, "_registry")


def test_public_names():
    for name in ("Tool", "ToolRegistry", "ToolResult", "ToolSchema", "function_tool"):
        assert getattr(rexlib, name) is getattr(__import__("rexlib.tools", fromlist=[name]), name)


@function_tool
def weather(city: str, days: int = 1, unit: Literal["c", "f"] = "c", detail: bool | None = None) -> str:
    """Forecast for a city.

    Longer text that is not part of the description."""
    return f"{city}:{days}:{unit}:{detail}"


def test_schema_from_signature():
    assert isinstance(weather, FunctionTool) and isinstance(weather, Tool)
    assert weather.name == "weather" and weather.description == "Forecast for a city."
    assert weather.to_openai() == {"type": "function", "function": {
        "name": "weather", "description": "Forecast for a city.",
        "parameters": {"type": "object", "required": ["city"], "properties": {
            "city": {"type": "string"}, "days": {"type": "integer", "default": 1},
            "unit": {"type": "string", "enum": ["c", "f"], "default": "c"},
            "detail": {"type": ["boolean", "null"], "default": None}}}}}


def test_execute_and_call():
    assert weather.execute(city="Varna", days=2) == "Varna:2:c:None"
    assert weather("Sofia", unit="f") == "Sofia:1:f:None"


def test_options_and_containers():
    @function_tool(name="sum_up", description="Add numbers.")
    def total(values: list[float], weights: dict[str, float] | None = None, tags: tuple[str, ...] = ()) -> float:
        return sum(values)

    assert total.name == "sum_up" and total.description == "Add numbers."
    props = total.schema.parameters["properties"]
    assert props == {"values": {"type": "array", "items": {"type": "number"}},
                     "weights": {"type": ["object", "null"], "default": None},
                     "tags": {"type": "array", "items": {"type": "string"}, "default": []}}
    assert total.schema.parameters["required"] == ["values"]
    assert total.execute(values=[1.0, 2.5]) == 3.5


def test_registry_takes_function_tools():
    reg = ToolRegistry()
    reg.register(weather)
    assert reg.get("weather") is weather and reg.get_openai_schemas() == [weather.to_openai()]


def test_bare_list_and_no_docstring():
    @function_tool
    def raw(items: list) -> None:  # type: ignore[type-arg]
        pass

    assert raw.schema.parameters["properties"] == {"items": {"type": "array"}} and raw.description == ""


@pytest.mark.parametrize("source, message", [
    ("def f(x): pass", "needs a type annotation"),
    ("def f(*args: int): pass", "cannot be tool parameters"),
    ("def f(**kw: int): pass", "cannot be tool parameters"),
    ("def f(x: int | str): pass", "unions other than"),
    ("def f(x: bytes): pass", "unsupported annotation"),
    ("def f(x: tuple[int, str]): pass", "fixed-length tuple"),
    ("def f(x: tuple[int]): pass", "fixed-length tuple"),
    ("def f(x: int, /): pass", "positional-only"),
    ("def f(x: typing.Literal[b'a']): pass", "unsupported Literal value"),
])
def test_refused_signatures(source, message):
    space: dict = {"typing": typing}
    exec(source, space)
    with pytest.raises(TypeError, match=message):
        function_tool(space["f"])


def test_nullable_literal_enum_types_and_defaults():
    @function_tool
    def pick(mode: Literal["a", "b"] | None = None, level: Literal[1, 2] = 1, mixed: Literal["x", 3] = "x",
             nums: list[int | None] | None = None) -> None:
        pass

    props = pick.schema.parameters["properties"]
    assert props["mode"] == {"type": ["string", "null"], "enum": ["a", "b", None], "default": None}
    assert props["level"] == {"type": "integer", "enum": [1, 2], "default": 1}
    assert props["mixed"] == {"type": ["string", "integer"], "enum": ["x", 3], "default": "x"}
    assert props["nums"] == {"type": ["array", "null"], "items": {"type": ["integer", "null"]}, "default": None}


@pytest.mark.parametrize("name", ["", "a" * 65, "has space", "dot.name", "ümlaut", "semi;colon"])
def test_tool_name_is_validated(name):
    with pytest.raises(TypeError, match="must match"):
        function_tool(name=name)(lambda x: x)


def test_valid_tool_names_and_unserialisable_default_left_out():
    @function_tool(name="a-B_9" + "x" * 59)
    def f(path: str = "p", limit: float = float("nan")) -> None:
        pass

    assert len(f.name) == 64
    assert f.schema.parameters["properties"] == {"path": {"type": "string", "default": "p"},
                                                 "limit": {"type": "number"}}
