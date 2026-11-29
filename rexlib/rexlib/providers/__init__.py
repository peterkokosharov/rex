# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Model clients: ``ChatRequest``, the ``Provider`` protocol, ``ProviderError``; ``OpenAIChat`` and
``AnthropicMessages`` live in ``rexlib.providers.openai`` and ``rexlib.providers.anthropic`` (not imported here, so ``rexlib.wire`` can use ``ChatRequest`` without a cycle)."""

from .base import ChatRequest, Provider
from .errors import ProviderError

__all__ = ["ChatRequest", "Provider", "ProviderError"]
