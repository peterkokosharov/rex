# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, nvidia-nemotron-super, claude-sonnet-5-5
# Licensed under MIT License

"""The small JSON Schema subset tool arguments are checked against (``check_args``, ``coerce_integers``)."""

from __future__ import annotations

import json
from typing import Any

CHECK_DEPTH = 32


def type_ok(value: Any, name: str) -> bool:
    if name == "object":
        return isinstance(value, dict)
    if name == "array":
        return isinstance(value, list)
    if name == "string":
        return isinstance(value, str)
    if name == "boolean":
        return isinstance(value, bool)
    if name == "null":
        return value is None
    if name == "integer":
        return (isinstance(value, int) and not isinstance(value, bool)) or \
            (isinstance(value, float) and value.is_integer())
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return True  # unknown type names are ignored


def _same(a: Any, b: Any) -> bool:
    """JSON equality: True is not 1."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    return a == b


def schema_types(schema: dict[str, Any]) -> list[str]:
    kind = schema.get("type")
    if isinstance(kind, str):
        return [kind]
    return [t for t in kind if isinstance(t, str)] if isinstance(kind, list) else []


def check_args(value: Any, schema: Any, path: str = "arguments", _depth: int = 0) -> str | None:
    """Check a value against a small JSON Schema subset; return the first problem or None.

    Supported: type (name or list), properties, required, enum, items, additionalProperties:false.
    Other keywords (and schemas deeper than a fixed limit) are ignored, never a failure.
    """
    if not isinstance(schema, dict) or _depth > CHECK_DEPTH:
        return None
    types = schema_types(schema)
    if types and not any(type_ok(value, t) for t in types):
        return f"{path} must be of type {'/'.join(types)}"
    enum = schema.get("enum")
    if isinstance(enum, list) and not any(_same(value, e) for e in enum):
        return f"{path} must be one of the allowed values"
    if isinstance(value, dict):
        return _check_object(value, schema, path, _depth)
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return _check_items(value, schema["items"], path, _depth)
    return None


def _check_object(value: dict[str, Any], schema: dict[str, Any], path: str, depth: int) -> str | None:
    """required, additionalProperties:false and the listed properties of an object value."""
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    required = schema.get("required")
    for key in required if isinstance(required, list) else []:
        if isinstance(key, str) and key not in value:
            return f"{path}.{key} is required"
    if schema.get("additionalProperties") is False:
        extra = sorted(k for k in value if k not in props)
        if extra:
            return f"{path}: unexpected property {json.dumps(extra[0][:64])}"
    for key, item in value.items():
        if key in props:
            problem = check_args(item, props[key], f"{path}.{key[:64]}", depth + 1)
            if problem:
                return problem
    return None


def _check_items(value: list[Any], items: dict[str, Any], path: str, depth: int) -> str | None:
    for i, item in enumerate(value):
        problem = check_args(item, items, f"{path}[{i}]", depth + 1)
        if problem:
            return problem
    return None


def coerce_integers(value: Any, schema: Any, _depth: int = 0) -> Any:
    """Return ``value`` with whole floats (1.0) turned into ints where the schema wants an integer.

    Run after check_args has passed (which accepts 1.0 but rejects 1.5 for "integer").
    """
    if not isinstance(schema, dict) or _depth > CHECK_DEPTH:
        return value
    types = schema_types(schema)
    if isinstance(value, float) and value.is_integer() and "integer" in types and "number" not in types:
        return int(value)
    if isinstance(value, dict):
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        return {k: coerce_integers(v, props[k], _depth + 1) if k in props else v for k, v in value.items()}
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return [coerce_integers(v, schema["items"], _depth + 1) for v in value]
    return value
