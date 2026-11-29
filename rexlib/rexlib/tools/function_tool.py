# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``function_tool``: turn a typed Python function into a ``Tool`` (JSON Schema from its signature).

Supported parameter types: ``str``, ``int``, ``float``, ``bool``, ``list[T]`` / ``tuple[T, ...]``, ``dict``,
``Literal[...]`` (an enum with its JSON type) and ``T | None`` (the schema also allows ``null``). A parameter
without a default is required; a default that is JSON (tuples as lists) is shown as ``"default"``. Refused:
``*args``, ``**kwargs``, positional-only parameters (a tool is called with keyword arguments), fixed-length
``tuple[A, B]`` and a tool name outside ``^[a-zA-Z0-9_-]{1,64}$`` (the name rule of the OpenAI and Anthropic tool
APIs). The description is the docstring's first paragraph unless given.
"""

from __future__ import annotations

import inspect
import json
import re
import types
import typing
from typing import Any, Callable, Literal, Union, overload

from .base import Tool, ToolSchema

_SCALARS: tuple[tuple[type, str], ...] = ((bool, "boolean"), (int, "integer"), (float, "number"), (str, "string"))
_NAME_RE = re.compile(r"[a-zA-Z0-9_-]{1,64}")


def _json_type(value: Any) -> str:
    """JSON Schema type name of one ``Literal`` value."""
    if value is None:
        return "null"
    for py_type, name in _SCALARS:
        if isinstance(value, py_type):
            return name
    raise TypeError(f"unsupported Literal value {value!r}")


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    """``schema`` that also allows ``null`` (``T | None``)."""
    out = dict(schema)
    kinds = out["type"] if isinstance(out["type"], list) else [out["type"]]
    out["type"] = kinds if "null" in kinds else [*kinds, "null"]
    if "enum" in out and None not in out["enum"]:
        out["enum"] = [*out["enum"], None]
    return out


def _literal_schema(args: tuple[Any, ...], where: str) -> dict[str, Any]:
    try:
        kinds = list(dict.fromkeys(_json_type(a) for a in args))
    except TypeError as exc:
        raise TypeError(f"{where}: {exc}") from None
    return {"type": kinds[0] if len(kinds) == 1 else kinds, "enum": list(args)}


def _array_schema(hint: Any, args: tuple[Any, ...], where: str) -> dict[str, Any]:
    is_tuple = hint is tuple or typing.get_origin(hint) is tuple
    if is_tuple and args and (len(args) != 2 or args[1] is not Ellipsis):
        raise TypeError(f"{where}: fixed-length tuple[...] is not supported (use tuple[T, ...] or list[T])")
    item = args[0] if args else None
    return {"type": "array", **({"items": _schema_of(item, where)} if item is not None else {})}


def _schema_of(hint: Any, where: str) -> dict[str, Any]:
    """JSON Schema of one annotation; TypeError for a type this module does not map."""
    origin = typing.get_origin(hint)
    args = typing.get_args(hint)
    if origin in (Union, types.UnionType):
        rest = [a for a in args if a is not type(None)]
        if len(rest) == 1:
            return _nullable(_schema_of(rest[0], where))
        raise TypeError(f"{where}: unions other than 'T | None' are not supported")
    if origin is Literal:
        return _literal_schema(args, where)
    if origin in (list, tuple) or hint in (list, tuple):
        return _array_schema(hint, args, where)
    if origin is dict or hint is dict:
        return {"type": "object"}
    for py_type, name in _SCALARS:
        if hint is py_type:
            return {"type": name}
    raise TypeError(f"{where}: unsupported annotation {hint!r}")


def _description(fn: Callable[..., Any]) -> str:
    doc = inspect.getdoc(fn) or ""
    return doc.split("\n\n", 1)[0].replace("\n", " ").strip()


def _json_default(value: Any) -> tuple[bool, Any]:
    """(True, value as JSON) when the default can be shown in the schema, else (False, None)."""
    if isinstance(value, tuple):
        value = list(value)
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        return False, None
    return True, value


def _property(param: inspect.Parameter, hints: dict[str, Any], where: str) -> dict[str, Any]:
    """The schema of one parameter (with its JSON default); TypeError for a parameter a tool cannot have."""
    if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
        raise TypeError(f"{where}: *args and **kwargs cannot be tool parameters")
    if param.kind is param.POSITIONAL_ONLY:
        raise TypeError(f"{where}: positional-only parameters cannot be tool parameters (tools get keywords)")
    if param.name not in hints:
        raise TypeError(f"{where}: every tool parameter needs a type annotation")
    schema = _schema_of(hints[param.name], where)
    if param.default is not param.empty:
        ok, value = _json_default(param.default)
        if ok:
            schema["default"] = value
    return schema


def build_schema(fn: Callable[..., Any], name: str | None = None, description: str | None = None) -> ToolSchema:
    """The ToolSchema of ``fn``: one property per parameter, required = parameters without a default."""
    tool_name = name or fn.__name__
    if not _NAME_RE.fullmatch(tool_name):
        raise TypeError(f"tool name {tool_name!r} must match ^[a-zA-Z0-9_-]{{1,64}}$")
    hints = typing.get_type_hints(fn)
    properties: dict[str, Any] = {}
    required: list[str] = []
    for param in inspect.signature(fn).parameters.values():
        properties[param.name] = _property(param, hints, f"{tool_name}({param.name})")
        if param.default is param.empty:
            required.append(param.name)
    parameters: dict[str, Any] = {"type": "object", "properties": properties, "required": required}
    return ToolSchema(tool_name, description if description is not None else _description(fn), parameters)


class FunctionTool(Tool):
    """A Tool that calls a plain function; calling the tool object calls the function."""

    def __init__(self, fn: Callable[..., Any], name: str | None = None, description: str | None = None) -> None:
        schema = build_schema(fn, name, description)
        super().__init__(schema.name, schema.description, schema)
        self.fn = fn

    def execute(self, **kwargs: Any) -> Any:
        return self.fn(**kwargs)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self.fn(*args, **kwargs)


@overload
def function_tool(fn: Callable[..., Any], /) -> FunctionTool: ...


@overload
def function_tool(*, name: str | None = None, description: str | None = None
                  ) -> Callable[[Callable[..., Any]], FunctionTool]: ...


def function_tool(fn: Callable[..., Any] | None = None, /, *, name: str | None = None,
                  description: str | None = None) -> FunctionTool | Callable[[Callable[..., Any]], FunctionTool]:
    """Decorator: ``@function_tool`` or ``@function_tool(name=..., description=...)`` gives a ``FunctionTool``."""
    if fn is not None:
        return FunctionTool(fn, name, description)

    def wrap(f: Callable[..., Any]) -> FunctionTool:
        return FunctionTool(f, name, description)

    return wrap
