<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-opus-5-5
Licensed under MIT License
-->

# rexlib changelog

## 0.9.0.dev0 (unreleased)

- `AnthropicMessages` (same constructor and methods as `OpenAIChat`) and `rexlib.wire.anthropic_messages`: the
  Messages API mapping moved from rex (request, stream folding unchanged), plus a non-streamed response parser,
  usage with cache tokens, error kinds from Anthropic error types, `tool_choice` mapping (auto, required, a named
  function) and thinking blocks kept on non-streamed answers and sent back. `request.extra` passes minus `deny`.
- `rexlib.providers`: `OpenAIChat(base_url, api_key, model, *, timeout, connect_timeout, http_backend, deny)` for
  any OpenAI Chat Completions endpoint (key value or resolver function, sent only over https or to loopback; stdlib
  HTTP backend by default, any `request()` backend such as `kikolib.http.client()` accepted); `ChatRequest`, the
  `Provider` protocol (`complete`, `stream`), `ProviderError` with kinds `auth`, `rate_limit` (+ `retry_after`),
  `server`, `timeout`, `network`, `bad_request`, `bad_response` and `retryable`; the key never appears in errors.
- `rexlib.wire.openai_chat`: the wire as pure functions (base URL rules, request body, completion and stream chunk
  parsing). Pass-through: everything is sent except a per-provider deny-list (`DENY_LISTS`), so vendor fields such
  as thought signatures, `reasoning_content` and `reasoning_details` survive.
- `rexlib.tools`: `Tool`, `ToolSchema`, `ToolResult`, `ToolRegistry` (instances only, no global registry), moved
  from rex; `ToolExecutor` in `rexlib.tools.executor`; new `function_tool` (schema from a typed signature).
- `rexlib.messages`: `ChatMessage`, `ToolCall`, `ChatCompletion`, `ChatCompletionChunk` (one class set, moved
  from rex) and `Usage` with cache-read and cache-write tokens (`token_usage` on completions and chunks).
- Package skeleton: `pyproject.toml` with its own version, lazy `rexlib/__init__.py`, empty public API.
