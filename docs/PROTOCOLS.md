<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
Licensed under MIT License
-->

# Protocols: JSON-lines bridge and ACP

How front-ends (the C++ TUI, the Qt GUI, the web front-end) and editors drive ai-rex as a child process. Moved from the README on
2026-11-29 (cleanup step 1). The JSONL wire protocol is also documented in the docstring of
`ai_runtime_rex/core/cli/jsonl_bridge.py`; the ACP server is `ai_runtime_rex/core/acp/server.py`.

## JSON-lines bridge for external UIs (`--jsonl`)

An external front-end (for example a C++ Turbo Vision TUI) can spawn rex as a background process and drive it
over stdin/stdout. One `AgentLoop` lives for the whole session, so conversation context survives between `chat` messages.
stdout is **only** JSON lines — no banners, no warnings. Diagnostics go to stderr.

```bash
AI_REX_LITELLM__BASE_URL=http://127.0.0.1:5000 \
AI_REX_LITELLM__API_KEY=dummy \
python3 -m runtime --jsonl --model gemini-lite
```

Incoming lines (UI → rex):

```json
{"type":"chat","text":"Create hello.c"}
{"type":"model","model":"gemini-lite"}
{"type":"command","name":"model","value":"gemini-lite"}
{"type":"reset"}
{"type":"stop"}
{"type":"bye"}
```

Outgoing lines (rex → UI):

```json
{"type":"ready","model":"gemini-lite"}
{"type":"token","text":"I'll "}
{"type":"tool_start","name":"fileops","args":{"operation":"write"}}
{"type":"tool_end","ok":true,"error":null}
{"type":"final","text":"Done."}
{"type":"usage","turn":{"input_tokens":120,"output_tokens":15},"session":{"input_tokens":340,"output_tokens":48},"estimated":false}
{"type":"error","message":"..."}
{"type":"reset_ok"}
{"type":"model_ok","model":"gemini-lite"}
{"type":"bye"}
```

`usage` follows every `final`: token counts summed over all model requests of that turn and over the whole session
(reset by `reset`). `estimated` is `true` when the provider sent no usage numbers and rex counted about 4 characters
per token instead.

Permission questions (when the gate says "ask"; for example a write in sandbox mode or an `ask` rule) use two more messages.
rex sends the question and waits; the UI must answer **every** `permission` exactly once, and a front-end that cannot
show it must answer `deny`:

```json
{"type":"permission","id":"perm-1","tool":"bash","kind":"exec","summary":"run ls","detail":"ls -la","args":{"command":"ls -la"},"rule":null,"reason":""}
{"type":"permission_reply","id":"perm-1","decision":"allow_once"}
```

`decision` is `allow_once`, `allow_always` (also stored as a per-workspace allow rule) or `deny`; any other value is a
deny. `rule` is the matching rule text or `null`; `reason` may be empty; `detail` is capped at 20000 characters. The reply
is read while `chat` is running. `stop` (which also interrupts the request), `bye`, a closed stdin, or no answer within
`permissions.ask_timeout` seconds (default 300) deny every open question; `bye` during a request also interrupts it.
A reply with an unknown or already closed id gets `{"type":"error","message":"unknown permission id: <id>"}`. The
interactive REPL asks on the terminal (`y` once, `a` always, anything else denies). A one-shot `ai-rex "prompt"` asks on
the terminal too when stdin and stderr are both a terminal; with `--json`, or when either is redirected, it denies every
question.

`stop` interrupts the running request from the reader thread, so a Stop button works without waiting for the answer.
Changing `model` updates the live loop; changing the workspace is done by starting rex in that directory (the UI passes
it as the child process cwd). `--ui-jsonl` is an alias of `--jsonl`.

## Agent Client Protocol (`ai-rex acp`)

Editors that speak [ACP](https://agentclientprotocol.com/) can add rex next to Claude, Codex or Gemini.
JetBrains AI Assistant (2026.1+) reads `agent_servers` from its AI Assistant settings:

```json
{
  "agent_servers": {
    "ai-rex": {
      "command": "/usr/bin/python3",
      "args": ["-m", "runtime", "acp", "--model", "gemini-lite"],
      "env": [
        { "name": "PYTHONPATH", "value": "/usr/lib/python3/dist-packages" },
        { "name": "AI_REX_LITELLM__BASE_URL", "value": "http://127.0.0.1:4000" },
        { "name": "AI_REX_LITELLM__API_KEY", "value": "dummy" }
      ]
    }
  }
}
```

From a source checkout use `python3 -m runtime acp ...` with `PYTHONPATH` pointing at the repo root; the ACP server
adds it to the child's `PYTHONPATH` automatically. `ai-rex acp` and `runtime --acp` are equivalent.

ACP sessions map to one rex `--jsonl` child each: `session/prompt` streams `agent_message_chunk` updates from rex
`token` events, `tool_start`/`tool_end` become `tool_call` updates, `session/cancel` sends `stop`, and
`session/close` sends `bye`. stdout is JSON-RPC only; diagnostics go to stderr.

Deliberately not advertised: `loadSession` (context lives in memory), image/audio prompts, MCP passthrough and
permission questions. The permission rules, hooks and mode defaults still apply in the rex child; until questions are
mapped to `session/request_permission`, every question is answered **deny** at once (logged on stderr). Tools run in
the Docker guard by default; with `--local-tools` they run on the host and every write or command without an allow
rule is denied, so use it only for local demos. Cost reporting is absent because rex reports tokens, not prices.
