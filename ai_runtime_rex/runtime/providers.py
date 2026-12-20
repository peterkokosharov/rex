# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""Native provider adapters (stdlib HTTP only) behind the OpenAI-shaped ``chat(body)`` seam of ``GatewayLLM``.

The internal representation is the OpenAI chat shape (messages with ``tool_calls`` / ``tool`` results, function
tool schemas, ``chat.completion.chunk`` dicts). The ``openai`` provider needs no adapter (the engine's own client
talks /v1/chat/completions: OpenAI, LiteLLM, kiko, NIM, vLLM, Ollama, llama.cpp, OpenRouter). This module maps that
shape to and from:

- ``anthropic``: native Messages API, ``POST {base}/v1/messages`` (x-api-key, anthropic-version, content blocks,
  tool_use / tool_result, SSE event types).

There is no native Gemini adapter: Gemini is used through its OpenAI-compatible endpoint (``provider = gemini`` in
``envconfig`` selects it).

The Anthropic wire itself (request mapping, stream folding, non-streamed response parsing) lives in
``rexlib.wire.anthropic_messages`` since rexlib step S5; this module keeps the app's urllib transport (redirects
refused, response size capped), ``aggregate`` and ``make_llm``. Errors are ``rexlib.ProviderError``.

Keys travel only in request headers and are never put into URLs, errors or logs.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from typing import Any, Callable, Optional

from rexlib.providers.errors import ProviderError, kind_for_status
from rexlib.wire import anthropic_messages as wire
from rexlib.wire.anthropic_messages import (  # noqa: F401 - names this module served before the move
    ANTHROPIC_VERSION, DEFAULT_MAX_TOKENS, LARGE_MAX_TOKENS, LARGE_OUTPUT_MODELS, model_max_tokens,
)

MAX_RESPONSE_BYTES = 64 * 1024 * 1024  # one streamed model reply; more is a broken or hostile endpoint


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: urllib would resend the key headers (x-api-key, Authorization) to
    whatever host the Location names. An API endpoint that redirects is misconfigured; say so instead."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:  # noqa: ANN001
        raise ProviderError(f"HTTP {code} redirect from {urllib.parse.urlparse(req.full_url).netloc} refused "
                            f"(keys are never sent on); use the final URL as base URL", kind=ProviderError.BAD_RESPONSE,
                            status=code)


_OPENER = urllib.request.build_opener(_NoRedirect)


def _open(url: str, headers: dict[str, str], body: dict, timeout: float) -> Any:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "text/event-stream", **headers})
    try:
        return _OPENER.open(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read(600).decode("utf-8", "replace").strip()
        except Exception:  # noqa: BLE001
            detail = ""
        raise ProviderError(f"HTTP {exc.code} from {urllib.parse.urlparse(url).netloc}: {detail}",
                            kind=kind_for_status(exc.code), status=exc.code, detail=detail[:300]) from None
    except OSError as exc:
        reason = getattr(exc, "reason", exc)
        kind = ProviderError.TIMEOUT if isinstance(reason, TimeoutError) else ProviderError.NETWORK
        raise ProviderError(f"cannot reach {urllib.parse.urlparse(url).netloc}: {reason}", kind=kind) from None


def _sse(resp: Any) -> Iterator[tuple[str, str]]:
    """Yield (event, data) from a Server-Sent-Events body (at most ``MAX_RESPONSE_BYTES``)."""
    event = ""
    data: list[str] = []
    total = 0
    for raw in resp:
        total += len(raw)
        if total > MAX_RESPONSE_BYTES:
            raise ProviderError(f"model response too large (over {MAX_RESPONSE_BYTES} bytes)",
                                kind=ProviderError.BAD_RESPONSE)
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if not line:
            if data:
                yield event, "\n".join(data)
            event, data = "", []
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        yield event, "\n".join(data)


def aggregate(chunks: Iterator[dict]) -> dict:
    """Fold chunk dicts into one non-streaming ``chat.completion`` dict."""
    content: list[str] = []
    calls: dict[Any, Any] = {}
    finish, usage = "stop", None
    for ch in chunks:
        usage = ch.get("usage") or usage
        for choice in ch.get("choices", []):
            d = choice.get("delta", {})
            if d.get("content"):
                content.append(d["content"])
            for tc in d.get("tool_calls") or []:
                cur = calls.setdefault(tc.get("index", 0), {"id": "", "type": "function",
                                                            "function": {"name": "", "arguments": ""}})
                cur["id"] = tc.get("id") or cur["id"]
                fn = tc.get("function") or {}
                cur["function"]["name"] = fn.get("name") or cur["function"]["name"]
                cur["function"]["arguments"] += fn.get("arguments") or ""
            finish = choice.get("finish_reason") or finish
    msg: dict[str, Any] = {"role": "assistant", "content": "".join(content)}
    if calls:
        msg["tool_calls"] = [calls[i] for i in sorted(calls)]
    return {"choices": [{"message": msg, "finish_reason": finish}], "usage": usage}


# ---------------------------------------------------------------- Anthropic (wire in rexlib)
anthropic_request = wire.build_request
_AnthropicStream = wire.AnthropicStream


def anthropic_events(events: Iterator[tuple[str, str]], model: str = "") -> Iterator[dict]:
    return wire.events_to_chunks(events, model)


def anthropic_chat(base_url: str, api_key: str, timeout: float = 600.0,
                   default_max_tokens: Optional[int] = None) -> Callable[[dict], Any]:
    url = base_url.rstrip("/").removesuffix("/v1") + "/v1/messages"

    def chat(body: dict) -> Any:
        resp = _open(url, {"x-api-key": api_key, "anthropic-version": ANTHROPIC_VERSION},
                     anthropic_request(body, default_max_tokens), timeout)
        stream = anthropic_events(_sse(resp), body.get("model", ""))
        return stream if body.get("stream") else aggregate(stream)

    return chat


def make_llm(config: Any) -> Any:
    """None for ``openai`` (the engine builds its own client); a ``GatewayLLM`` for anthropic.

    Works for every config source (environment, ``--config``, ``--env-file``): the provider name is normalised
    (``Anthropic`` = ``anthropic``, ``auto`` follows the base URL), an unknown one is a ValueError, and a missing
    base URL, key or model is filled like ``envconfig.resolve_endpoint`` does, or reported as a ValueError.
    """
    from ai_runtime_rex.runtime.envconfig import GEMINI_OPENAI_URL, KEY_ENV, PUBLIC_MODEL, PUBLIC_URL, detect_provider

    lite = config.get("liteLLM", {}) or {}
    if not isinstance(lite, dict):
        raise ValueError("liteLLM settings must be a mapping")
    raw = str(lite.get("provider") or "openai").strip().lower()
    if raw == "gemini":
        raise ValueError("provider gemini has no native adapter any more: use provider openai with base_url "
                         f"{GEMINI_OPENAI_URL} and the key in GEMINI_API_KEY (or set provider gemini through "
                         "--provider / AI_REX_PROVIDER / rex.config, which selects that endpoint)")
    kind = detect_provider(raw, lite.get("base_url")) if raw == "auto" else raw
    if kind == "openai":
        return None
    if kind != "anthropic":
        raise ValueError(f"unknown provider {lite.get('provider')!r} (use auto, openai, anthropic or gemini)")
    from ai_runtime_rex.runtime.embed import GatewayLLM

    base_url = lite.get("base_url") or PUBLIC_URL[kind]
    api_key = (lite.get("api_key") or os.environ.get("AI_REX_API_KEY") or os.environ.get(KEY_ENV[kind])
               or os.environ.get("LITELLM_API_KEY"))
    if not api_key or api_key == "none":
        raise ValueError(f"provider {kind} needs an API key: set {KEY_ENV[kind]} (or use --api-key-env NAME)")
    model = lite.get("model") or PUBLIC_MODEL[kind]
    try:
        timeout = float(lite.get("timeout") or 600.0)
        raw_max = lite.get("max_tokens") or os.environ.get("AI_REX_MAX_TOKENS")
        max_tokens = int(raw_max) if raw_max not in (None, "") else None
    except (TypeError, ValueError):
        raise ValueError("liteLLM.timeout and max_tokens (AI_REX_MAX_TOKENS) must be numbers") from None
    chat = anthropic_chat(base_url, api_key, timeout, default_max_tokens=max_tokens)
    return GatewayLLM(chat, model)
