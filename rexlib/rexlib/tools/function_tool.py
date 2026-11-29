# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``function_tool``: turn a typed Python function into a ``Tool`` (JSON Schema from its signature).

Supported parameter types: ``str``, ``int``, ``float``, ``bool``, ``list[T]`` / ``tuple[T, ...]``, ``dict``,
``Literal[...]`` (an enum) and ``T | None`` (optional). A parameter without a default is required; ``*args`` and
``**kwargs`` are refused. The description is the docstring's first paragraph unless given.
"""

from __future__ import annotations

import inspect
import types
import typing
from typing import Any, Callable, Literal, Union, overload

from .base import Tool, ToolSchema

_SCALARS: tuple[tuple[type, str], ...] = ((bool, "boolean"), (int, "integer"), (float, "number"), (str, "string"))


def _schema_of(hint: Any, where: str) -> dict[str, Any]:
    """JSON Schema of one annotation; TypeError for a type this module does not map."""
    origin = typing.get_origin(hint)
    args = typing.get_args(hint)
    if origin in (Union, types.UnionType):
        rest = [a for a in args if a is not type(None)]
        if len(rest) == 1:
            return _schema_of(rest[0], where)
        raise TypeError(f"{where}: unions other than 'T | None' are not supported")
    if origin is Literal:
        return {"enum": list(args)}
    if origin in (list, tuple) or hint in (list, tuple):
        item = args[0] if args else None
        return {"type": "array", **({"items": _schema_of(item, where)} if item not in (None, Ellipsis) else {})}
    if origin is dict or hint is dict:
        return {"type": "object"}
    for py_type, name in _SCALARS:
        if hint is py_type:
            return {"type": name}
    raise TypeError(f"{where}: unsupported annotation {hint!r}")


def _description(fn: Callable[..., Any]) -> str:
    doc = inspect.getdoc(fn) or ""
    return doc.split("\n\n", 1)[0].replace("\n", " ").strip()


def build_schema(fn: Callable[..., Any], name: str | None = None, description: str | None = None) -> ToolSchema:
    """The ToolSchema of ``fn``: one property per parameter, required = parameters without a default."""
    tool_name = name or fn.__name__
    hints = typing.get_type_hints(fn)
    properties: dict[str, Any] = {}
    required: list[str] = []
    for param in inspect.signature(fn).parameters.values():
        where = f"{tool_name}({param.name})"
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            raise TypeError(f"{where}: *args and **kwargs cannot be tool parameters")
        if param.name not in hints:
            raise TypeError(f"{where}: every tool parameter needs a type annotation")
        properties[param.name] = _schema_of(hints[param.name], where)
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
