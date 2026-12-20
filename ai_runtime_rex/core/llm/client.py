# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia nemotron ultra, claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""LiteLLM client using kikolib.http for OpenAI-compatible API.

The wire (base URL rules, request body, SSE decoding, HTTP error messages) is shared with ``rexlib.OpenAIChat``
through ``rexlib.wire.openai_chat`` and ``rexlib.providers.errors`` (rexlib step S4). This class keeps what the app
needs on top: ``from_config``, kikolib retries on 429/5xx/connect errors, the raw non-streaming response, the
LiteLLM model probes. HTTP errors raise ``rexlib.ProviderError`` (a ``RuntimeError``) with the old message.
"""

from __future__ import annotations

import json
import os
from typing import Any, AsyncIterator, Iterator, Optional

from ..config import Config
from kikolib import http, retry
from kikolib.http import HttpBackend, Response
# One message class set (C9 fixed in rexlib step S2); re-exported here for old importers.
from rexlib.messages import ChatCompletion, ChatCompletionChunk, ChatMessage, ToolCall  # noqa: F401
from rexlib.providers.base import ChatRequest
from rexlib.providers.errors import http_error
from rexlib.wire import openai_chat as wire

# Seconds per HTTP read. One agent step through a CLI gateway can take 20-80 s or more, so 60 s was too short.
DEFAULT_TIMEOUT = 600.0


# (path prefix of the OpenAI endpoints, query string) for a base URL; shared with rexlib.OpenAIChat.
_api_root = wire.api_root


# A LiteLLM ``max_tokens`` below this is taken as an output limit, not a window.
MIN_MAX_TOKENS_WINDOW = 32768


class LiteLLMClient:
    """Client for LiteLLM proxy (OpenAI-compatible API)."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = DEFAULT_TIMEOUT,
        http_backend: Optional[HttpBackend] = None,
    ) -> None:
        # Endpoints are <api base>/chat/completions and <api base>/models; a bare host gets /v1 (_api_root).
        self.api_base, self._query = _api_root(base_url)
        # LiteLLM's own /model/info sits at the host root, next to /v1.
        self.base_url = self.api_base.removesuffix("/v1")
        self.api_key = api_key
        self.default_model = model
        self.timeout = timeout
        self._http = http_backend or http.client()
        self._retry_policy = retry.RetryPolicy()
        self._window_cache: dict[str, Optional[int]] = {}

    @classmethod
    def from_config(cls, config: Config) -> "LiteLLMClient":
        lite_cfg = config.get("liteLLM", {})
        base_url = lite_cfg.get("base_url") or os.environ.get("LITELLM_BASE_URL")
        api_key = lite_cfg.get("api_key") or os.environ.get("LITELLM_API_KEY")
        model = lite_cfg.get("model") or "gpt-4o"
        timeout = lite_cfg.get("timeout", DEFAULT_TIMEOUT)

        if not base_url:
            raise ValueError("liteLLM.base_url is not set in the configuration")
        if not api_key:
            raise ValueError("liteLLM.api_key is not set in the configuration")

        return cls(base_url, api_key, model, timeout)

    def _headers(self, stream: bool = False) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if stream:
            headers["Accept"] = "text/event-stream"
        return headers

    def _parse_sse_line(self, line: str) -> Optional[dict[str, Any]]:
        """Parse a single SSE data line."""
        if not line.startswith("data: "):
            return None
        data: Any = line[6:].strip()
        try:
            from rex_tools.native import parse_sse_data
            parsed = parse_sse_data(line)
        except Exception:
            parsed = None
        if parsed is not None:
            data = parsed
        event = wire.decode_sse_data(data)
        if event == wire.STREAM_DONE:
            return {"done": True}
        return event if isinstance(event, dict) else None

    def list_models(self) -> list[dict[str, Any]]:
        """GET <api base>/models"""
        url = self._url("/models")
        resp = self._request_with_retry("GET", url, headers=self._headers())
        if resp.status != 200:
            raise RuntimeError(f"Failed to list models: {resp.status}")
        data = resp.json()
        return data.get("data", [])

    def context_window(self, model: Optional[str] = None, timeout: float = 3.0) -> Optional[int]:
        """Context window the endpoint reports for ``model``, or None.

        Tries the LiteLLM proxy ``GET /model/info`` (``max_input_tokens``;
        ``max_tokens`` only when it is at least 32768, since it is usually the
        output limit) and then ``GET <api base>/models`` (``context_length`` and similar). One short
        attempt per model, cached for the life of the client; any failure
        returns None silently.
        """
        name = model or self.default_model
        if name in self._window_cache:
            return self._window_cache[name]
        found: Optional[int] = None
        try:
            found = self._probe_model_info(name, timeout) or self._probe_v1_models(name, timeout)
        except Exception:
            found = None
        self._window_cache[name] = found
        return found

    def _url(self, path: str) -> str:
        """<api base><path>, with the base URL's query string (Azure ``api-version``) at the end."""
        return f"{self.api_base}{path}" + (f"?{self._query}" if self._query else "")

    def _probe_get(self, url: str, timeout: float) -> Any:
        resp = self._http.request("GET", url, headers=self._headers(), timeout=timeout)
        if resp.status != 200:
            return None
        return resp.json()

    @staticmethod
    def _positive(value: Any) -> Optional[int]:
        try:
            number = int(value)
        except (TypeError, ValueError):
            return None
        return number if number > 0 else None

    def _probe_model_info(self, name: str, timeout: float) -> Optional[int]:
        data = self._probe_get(f"{self.base_url}/model/info", timeout)
        for entry in (data or {}).get("data") or []:
            if not isinstance(entry, dict) or entry.get("model_name") != name:
                continue
            info = entry.get("model_info") or {}
            found = self._positive(info.get("max_input_tokens"))
            if found:
                return found
            # LiteLLM's max_tokens is often the OUTPUT limit (4k-16k); trusting it
            # would compact far too early. Only a large value can be a window.
            out = self._positive(info.get("max_tokens"))
            return out if out and out >= MIN_MAX_TOKENS_WINDOW else None
        return None

    def _probe_v1_models(self, name: str, timeout: float) -> Optional[int]:
        data = self._probe_get(self._url("/models"), timeout)
        for entry in (data or {}).get("data") or []:
            if not isinstance(entry, dict) or entry.get("id") != name:
                continue
            for key in ("context_length", "context_window", "max_model_len", "max_context_length"):
                value = self._positive(entry.get(key))
                if value:
                    return value
        return None

    def chat_completion(
        self,
        messages: list[ChatMessage],
        model: Optional[str] = None,
        tools: Optional[list[dict[str, Any]]] = None,
        tool_choice: Optional[str | dict[str, Any]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        stream: bool = False,
    ) -> Response | Iterator[ChatCompletionChunk]:
        """POST <api base>/chat/completions"""
        url = self._url("/chat/completions")

        request = ChatRequest(messages, model=model, tools=tools, tool_choice=tool_choice, temperature=temperature,
                              max_tokens=max_tokens)
        payload = wire.build_payload(request, self.default_model, stream=stream)
        body = json.dumps(payload).encode("utf-8")

        if stream:
            return self._stream_chat(url, body)
        else:
            resp = self._request_with_retry("POST", url, headers=self._headers(), body=body)
            self._check_status(resp, url)
            return resp

    def _request_with_retry(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes | None = None,
    ) -> Response:
        def send() -> Response:
            return self._http.request(
                method, url, headers=headers, body=body, timeout=self.timeout
            )

        resp, _ = retry.send_with_retry(send, self._retry_policy)
        return resp

    def _check_status(self, resp: Any, url: str) -> None:
        """Turn an HTTP error into a clear exception instead of an empty answer."""
        status = getattr(resp, "status", 200)
        if not isinstance(status, int) or status < 400:
            return
        raw: Any = b""
        try:
            raw = resp.read()
        except Exception:
            pass
        raise http_error(status, url, raw, getattr(resp, "headers", None), self.api_key)

    def _stream_chat(
        self, url: str, body: bytes
    ) -> Iterator[ChatCompletionChunk]:
        resp = self._http.request(
            "POST", url, headers=self._headers(stream=True), body=body, timeout=self.timeout, stream=True
        )

        try:
            if getattr(resp, "status", 200) == 400 and b"stream_options" in body:
                # Some endpoints reject stream_options: retry once without it (no usage numbers then).
                try:
                    detail = resp.read()
                except Exception:
                    detail = b""
                if wire.rejects_stream_options(400, detail):
                    resp.close()
                    resp = self._http.request(
                        "POST", url, headers=self._headers(stream=True),
                        body=wire.without_stream_options(body), timeout=self.timeout, stream=True
                    )
                else:
                    raise http_error(400, url, detail, getattr(resp, "headers", None), self.api_key)
            self._check_status(resp, url)
            for line in resp.iter_lines():
                if not line.strip():
                    continue
                parsed = self._parse_sse_line(line)
                if not parsed:
                    continue
                if parsed.get("done"):
                    break
                yield ChatCompletionChunk.from_dict(parsed)
        finally:
            resp.close()

    async def achat_completion(  # NOSONAR S7503 - async interface over the sync client
        self,
        messages: list[ChatMessage],
        model: Optional[str] = None,
        tools: Optional[list[dict[str, Any]]] = None,
        tool_choice: Optional[str | dict[str, Any]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        stream: bool = False,
    ) -> Response | AsyncIterator[ChatCompletionChunk]:
        """Async version - delegates to sync for now (kikolib is sync)."""
        # Note: true async is not implemented (kikolib is sync); add it when a caller needs it.
        if stream:
            async def async_gen():
                for chunk in self.chat_completion(
                    messages, model, tools, tool_choice, temperature, max_tokens, stream=True
                ):
                    yield chunk
            return async_gen()
        else:
            return self.chat_completion(
                messages, model, tools, tool_choice, temperature, max_tokens, stream=False
            )


def create_client(config: Optional[Config] = None) -> LiteLLMClient:
    """Factory function to create client from global config."""
    if config is None:
        from ..config import get_config
        config = get_config()
    return LiteLLMClient.from_config(config)