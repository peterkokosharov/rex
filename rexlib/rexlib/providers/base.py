# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``ChatRequest`` (one model call, provider-neutral) and the ``Provider`` protocol every client implements."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from ..messages import ChatCompletion, ChatCompletionChunk, ChatMessage

_CREDENTIAL_KEYS = frozenset({"api_key", "apikey", "authorization", "x_api_key", "key", "access_token", "token"})


@dataclass(frozen=True)
class ChatRequest:
    """One model call.

    ``messages`` are ``ChatMessage`` objects or plain dicts in the OpenAI message shape; a dict is sent as given
    (minus the provider's deny-list), so vendor fields such as Gemini's ``extra_content.google.thought_signature``,
    DeepSeek's ``reasoning_content`` or OpenRouter's ``reasoning_details`` survive a round trip when the caller
    passes the raw assistant message back. ``model`` None means the provider's default model. ``None`` and empty
    values are left out of the request. ``extra`` holds further request fields (``reasoning_effort``, ``seed``,
    ``response_format``, a vendor's own keys ...); they are sent unless the provider's deny-list names them.
    Credential-looking ``extra`` keys (``api_key``, ``authorization``, ``x-api-key`` ...) are refused with
    ``ValueError``: keys belong to the provider object, never into a request body.
    """

    messages: Sequence[ChatMessage | Mapping[str, Any]]
    model: str | None = None
    tools: Sequence[Mapping[str, Any]] | None = None
    tool_choice: str | Mapping[str, Any] | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        bad = sorted(k for k in self.extra if k.lower().replace("-", "_") in _CREDENTIAL_KEYS)
        if bad:
            raise ValueError(f"ChatRequest.extra must not carry credentials: {', '.join(bad)}")


@runtime_checkable
class Provider(Protocol):
    """A model client: ``complete`` returns the whole answer; ``stream`` yields chunks, the last carrying usage
    when the server sends it. Both raise ``ProviderError`` on failure."""

    def complete(self, request: ChatRequest) -> ChatCompletion: ...

    def stream(self, request: ChatRequest) -> Iterator[ChatCompletionChunk]: ...
