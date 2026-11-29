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

ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_MAX_TOKENS = 8192  # output limit for models not listed below
# Claude Sonnet / Opus write whole files through tool arguments; 8192 cut them off ("Invalid tool arguments").
LARGE_OUTPUT_MODELS = ("sonnet", "opus")
LARGE_MAX_TOKENS = 32000
MAX_RESPONSE_BYTES = 64 * 1024 * 1024  # one streamed model reply; more is a broken or hostile endpoint


class ProviderError(RuntimeError):
    pass


def model_max_tokens(model: str) -> int:
    """Output token limit to ask for when the caller set none."""
    name = (model or "").lower()
    return LARGE_MAX_TOKENS if any(m in name for m in LARGE_OUTPUT_MODELS) else DEFAULT_MAX_TOKENS


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: urllib would resend the key headers (x-api-key, Authorization) to
    whatever host the Location names. An API endpoint that redirects is misconfigured; say so instead."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:  # noqa: ANN001
        raise ProviderError(f"HTTP {code} redirect from {urllib.parse.urlparse(req.full_url).netloc} refused "
                            f"(keys are never sent on); use the final URL as base URL")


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
        raise ProviderError(f"HTTP {exc.code} from {urllib.parse.urlparse(url).netloc}: {detail}") from None
    except OSError as exc:
        raise ProviderError(f"cannot reach {urllib.parse.urlparse(url).netloc}: {getattr(exc, 'reason', exc)}") from None


def _sse(resp: Any) -> Iterator[tuple[str, str]]:
    """Yield (event, data) from a Server-Sent-Events body (at most ``MAX_RESPONSE_BYTES``)."""
    event = ""
    data: list[str] = []
    total = 0
    for raw in resp:
        total += len(raw)
        if total > MAX_RESPONSE_BYTES:
            raise ProviderError(f"model response too large (over {MAX_RESPONSE_BYTES} bytes)")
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


def _chunk(delta: dict, finish: Optional[str] = None, usage: Optional[dict] = None, model: str = "") -> dict:
    out: dict[str, Any] = {"model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    if usage:
        out["usage"] = usage
    return out


def _tool_calls_of(body: dict) -> list[dict]:
    """OpenAI function tool schemas as plain (name, description, parameters) dicts."""
    out = []
    for t in body.get("tools") or []:
        fn = t.get("function", t)
        out.append({"name": fn["name"], "description": fn.get("description", ""),
                    "parameters": fn.get("parameters") or {"type": "object", "properties": {}}})
    return out


def _loads(text: Any) -> dict:
    if isinstance(text, dict):
        return text
    try:
        value = json.loads(text or "{}")
        return value if isinstance(value, dict) else {"value": value}
    except json.JSONDecodeError:
        return {}


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return "" if content is None else str(content)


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


# ---------------------------------------------------------------- Anthropic
def _assistant_blocks(m: dict) -> list[dict]:
    """An OpenAI assistant message as Anthropic content blocks (text, then tool_use)."""
    blocks: list[dict] = []
    if _text(m.get("content")):
        blocks.append({"type": "text", "text": _text(m.get("content"))})
    for tc in m.get("tool_calls") or []:
        fn = tc.get("function", {})
        blocks.append({"type": "tool_use", "id": tc.get("id", ""), "name": fn.get("name", ""),
                       "input": _loads(fn.get("arguments"))})
    return blocks


def _anthropic_messages(body: dict) -> tuple[list[str], list[dict]]:
    """(system texts, Anthropic messages); consecutive tool results become one user message."""
    system, messages = [], []
    pending_results: list[dict] = []

    def flush() -> None:
        if pending_results:
            messages.append({"role": "user", "content": list(pending_results)})
            pending_results.clear()

    for m in body.get("messages", []):
        role = m.get("role")
        if role == "system":
            system.append(_text(m.get("content")))
        elif role == "tool":
            pending_results.append({"type": "tool_result", "tool_use_id": m.get("tool_call_id", ""),
                                    "content": _text(m.get("content"))})
        else:
            flush()
            if role != "assistant":
                messages.append({"role": "user", "content": _text(m.get("content"))})
            else:
                blocks = _assistant_blocks(m)
                if blocks:
                    messages.append({"role": "assistant", "content": blocks})
    flush()
    return system, messages


def anthropic_request(body: dict, default_max_tokens: Optional[int] = None) -> dict:
    system, messages = _anthropic_messages(body)
    req: dict[str, Any] = {"model": body["model"], "messages": messages, "stream": True,
                           "max_tokens": body.get("max_tokens") or default_max_tokens
                           or model_max_tokens(body["model"])}
    if system:
        req["system"] = "\n\n".join(s for s in system if s)
    if body.get("temperature") is not None:
        req["temperature"] = body["temperature"]
    tools = _tool_calls_of(body)
    if tools:
        req["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                        for t in tools]
        if body.get("tool_choice") == "none":
            req["tool_choice"] = {"type": "none"}
    return req


class _AnthropicStream:
    """State of one Anthropic SSE stream turned into OpenAI chunks (tool indexes, usage, stop reason)."""

    def __init__(self, model: str) -> None:
        self.model = model
        self.tool_index: dict[int, int] = {}
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0}
        self.stop: Optional[str] = None

    def chunks(self, kind: str, obj: dict) -> Iterator[dict]:
        if kind == "message_start":
            u = (obj.get("message") or {}).get("usage") or {}
            self.usage["prompt_tokens"] = int(u.get("input_tokens") or 0)
        elif kind == "content_block_start":
            yield from self._block_start(obj)
        elif kind == "content_block_delta":
            yield from self._block_delta(obj)
        elif kind == "message_delta":
            self.stop = (obj.get("delta") or {}).get("stop_reason") or self.stop
            self.usage["completion_tokens"] = int((obj.get("usage") or {}).get("output_tokens") or 0)
        elif kind == "error":
            raise ProviderError(f"anthropic: {(obj.get('error') or {}).get('message', 'stream error')}")

    def _block_start(self, obj: dict) -> Iterator[dict]:
        block = obj.get("content_block") or {}
        if block.get("type") == "tool_use":
            n = len(self.tool_index)
            self.tool_index[obj["index"]] = n
            yield _chunk({"tool_calls": [{"index": n, "id": block.get("id", ""), "type": "function",
                                          "function": {"name": block.get("name", ""), "arguments": ""}}]},
                         model=self.model)

    def _block_delta(self, obj: dict) -> Iterator[dict]:
        d = obj.get("delta") or {}
        if d.get("type") == "text_delta":
            yield _chunk({"content": d.get("text", "")}, model=self.model)
        elif d.get("type") == "input_json_delta" and obj.get("index") in self.tool_index:
            yield _chunk({"tool_calls": [{"index": self.tool_index[obj["index"]],
                                          "function": {"arguments": d.get("partial_json", "")}}]}, model=self.model)

    def last(self) -> dict:
        finish = {"tool_use": "tool_calls", "max_tokens": "length"}.get(self.stop or "", "stop")
        return _chunk({}, finish=finish, usage=self.usage, model=self.model)


def anthropic_events(events: Iterator[tuple[str, str]], model: str = "") -> Iterator[dict]:
    stream = _AnthropicStream(model)
    for event, data in events:
        if not data or data == "[DONE]":
            continue
        obj = json.loads(data)
        yield from stream.chunks(obj.get("type") or event, obj)
    yield stream.last()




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
