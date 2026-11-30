# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""One model tried for one gateway call, shared by ``complete`` (``router``) and ``stream`` (``stream``): the
attempt record, the request sent to the model, the error after every model failed, names in messages."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass

from rexlib.providers.base import ChatRequest
from rexlib.providers.errors import ProviderError

from .config import ModelConfig


@dataclass(frozen=True)
class Attempt:
    """One model tried for one call: what its audit event and its cost record need."""

    target: str
    scope: str
    model: ModelConfig
    request: ChatRequest
    started: float


def prepare(model: ModelConfig, request: ChatRequest) -> ChatRequest:
    """The request for ``model``: its upstream name, ``max_tokens`` clamped to ``max_output``."""
    max_tokens = request.max_tokens
    if model.max_output is not None:
        max_tokens = model.max_output if max_tokens is None else min(max_tokens, model.max_output)
    return dataclasses.replace(request, model=model.model, max_tokens=max_tokens)


def exhausted(target: str, failures: list[tuple[str, ProviderError]]) -> ProviderError:
    """The error after every model failed: each model with its error kind; the last error's kind and status."""
    last = failures[-1][1]
    tried = ", ".join(f"{model_id} ({error.kind})" for model_id, error in failures)
    error = ProviderError(f"every model of {show(target)} failed: {tried}; last: {last}", kind=last.kind,
                          status=last.status, retry_after=last.retry_after, detail=last.detail)
    error.__cause__ = last
    return error


def show(name: object) -> str:
    """A caller's name for a message: ``repr``, cut to 40 characters."""
    text = str(name)
    return repr(text if len(text) <= 40 else text[:40] + "...")
