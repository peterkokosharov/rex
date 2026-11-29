<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-opus-5-5
Licensed under MIT License
-->

# rexlib changelog

## 0.9.0.dev0 (unreleased)

- `rexlib.messages`: `ChatMessage`, `ToolCall`, `ChatCompletion`, `ChatCompletionChunk` (one class set, moved
  from rex) and `Usage` with cache-read and cache-write tokens (`token_usage` on completions and chunks).
- Package skeleton: `pyproject.toml` with its own version, lazy `rexlib/__init__.py`, empty public API.
