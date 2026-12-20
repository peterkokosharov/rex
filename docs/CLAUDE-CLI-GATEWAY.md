<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
Licensed under MIT License
-->

# Claude CLI gateway (no API key; tools emulated, run by rex)

Moved from the README on 2026-11-29 (cleanup step 1). The gateway itself is `scripts/claude_cli_gateway.py`.

## Layout and deploy contract

Since cleanup step 15 (2026-11-29) `scripts/claude_cli_gateway.py` is only the entry point (arguments, token,
startup checks, `main`); the code is the package `scripts/cgw/` next to it: `errors`, `request` (models, tools,
`tool_choice`), `schema` (argument checks), `envelope` (the JSON envelope), `native` (Claude's XML call markup),
`prompt` (stdin prompt), `reply` (`interpret_reply`, salvage), `turn` (`run_tool_turn`: retry and nudge),
`responses` (OpenAI bodies, SSE), `process` (`claude` command line, flag probe, runner) and `server` (HTTP,
Host/token checks, slots). Only `native` and `process` are Claude specific.

- Start command unchanged: `<python> -I scripts/claude_cli_gateway.py --port P --token-file F` (same flags). The
  script puts its own folder on `sys.path` (isolated mode does not), then imports `cgw`.
- A deployment copies **the script and the `scripts/cgw/` folder** (the `*.py` files, no `__pycache__`), plus
  `procutil.py`, which the gateway looks for at `ai_runtime_rex/core/procutil.py` or `runtimelib/procutil.py`
  beside `scripts/`. kiko's portable installer copied only the script so far; it must also copy `scripts/cgw/*.py`
  to `gateway/scripts/cgw/`, else the gateway stops at start with `ModuleNotFoundError: No module named 'cgw'`.
- `tests/test_cgw_deploy.py` runs the script with `python -I` from the repo and from that copied layout.

`scripts/claude_cli_gateway.py` is a small stdlib-only OpenAI-compatible gateway that answers
`/v1/models` and `/v1/chat/completions` by running the locally logged-in `claude` CLI
(`claude -p --model <m> --output-format json --tools ""`, prompt on stdin). No API key is needed.

- Binds to `127.0.0.1` only; default port 4000. Requests whose `Host` header is not `127.0.0.1` or
  `localhost` (with or without this port) get 403, which stops DNS-rebinding attacks from a browser.
- POST bodies must be sent as `Content-Type: application/json` (else 415).
- Without a token any `Authorization` header is accepted. With a token `T` every request needs
  `Authorization: Bearer T` (constant-time compare); set `AI_REX_LITELLM__API_KEY=T` in rex.
  The token comes from `--token-file F` (file content, whitespace stripped), else `--token T`, else the
  `AI_REX_GATEWAY_TOKEN` environment variable (the old name `REX_GATEWAY_TOKEN` still works as a fallback). `--token` works but prints a warning: command-line
  arguments are visible to other users in the process list.
- Models: `haiku` (default), `sonnet`, `opus`, or a full id such as `claude-sonnet-4-6` (`claude-` followed by a
  letter or digit; no `..`, no trailing `.` or `-`, brackets only as a suffix such as `[1m]`; else 400).
- Tools are emulated and always run in rex, never in `claude`: the CLI keeps `--tools ""`, `--strict-mcp-config`
  and `--safe-mode`, and never gets `--mcp-config`. When a request has `tools` and `tool_choice` is not
  `"none"`, the gateway lists the tools once in the prompt, shows earlier calls as JSON and earlier results as
  `<tool_result ... untrusted="true">` blocks (the model is told never to follow instructions found there; user
  messages, tool results and tool descriptions are neutralised: tool_result tags are escaped and a line that looks
  like a gateway section header or label such as `[Reply]` or `User:` gets a `| ` prefix), and
  asks for one JSON object: `{"tool_calls":[{"name":...,"arguments":{...}}]}` or `{"content":"..."}`.
  It checks each call (known tool name, the forced tool for `tool_choice` with a function name, at most one call
  with `parallel_tool_calls:false`, at most 16 calls, arguments a JSON object that matches the tool's
  `type`/`properties`/`required`/`enum`/`items`/`additionalProperties:false`) and returns OpenAI `tool_calls`
  with fresh `call_...` ids and `finish_reason:"tool_calls"`. rex then runs the calls through its own guard,
  permissions and hooks, as with any other backend.
- A plain-text reply under `tool_choice:"auto"` is returned as the answer. A broken envelope, an invalid call,
  or no call under `"required"`/a forced tool gets one retry; a second failure is HTTP 502
  `tool_protocol_error` (a half-valid set of calls is never passed on). One `--timeout` deadline covers both
  attempts; with less than 10 s left the retry is skipped (504). `usage` adds up both attempts. A retry whose
  reply again holds a call that cannot be read is also 502; it is never passed on as the answer.
- Under `"auto"` a reply that is one JSON object without `content`/`tool_calls` is the answer text (the answer
  happens to be JSON), unless it is call-shaped: a call `type` (`function`, `tool_use`, ...), a wrapper object
  (`function`, `function_call`, `tool_use`, ...), `arguments`/`parameters`, a tool's name (any case), or a name
  key (`name`, `tool`, ...) together with an argument key (`input`, `args`, ...); that is a broken call and gets
  the retry. Plain data such as `{"input": "a", "output": "b"}` stays an answer.
- Call markup counts as an attempted call only when it starts a line outside code (fenced, indented or
  `` `inline` ``), or is a complete `{"tool_calls":[...]}` object; prose that merely quotes a tag or the
  `"tool_calls"` key is returned as content.
- Tool mode passes a one-line `--system-prompt` and reads the envelope from the CLI's plain text reply.
  `--json-schema` (a fixed envelope schema) is opt-in only: with it the CLI forces its own StructuredOutput
  tool and the model can lose the call (seen 2026-11-28, CLI 2.1.332). Two harmless shapes are repaired
  without a retry: an OpenAI-style call (`{"function":{"name","arguments"}}`) and arguments given as a JSON
  string holding an object. Prose that refuses or announces a tool, or wraps an envelope, gets one nudge.
- The CLI's own tools are always off: `--tools ""`, `--strict-mcp-config`, and when the CLI lists them
  `--permission-mode dontAsk` and `--disable-slash-commands` (the session then reports no tools, no MCP
  servers, no skills). Only the client runs tools.
- Caps: at most 64 tools, 16 KB per tool definition (else 413), a prompt of at most 1,000,000 characters
  (else 413; nothing is cut, rex's compaction owns the context size), 256 KB of arguments per call.
- `stream: true` is answered as SSE after the CLI has finished: one content chunk, a stop chunk, `[DONE]`; on
  a tool turn the first chunk carries all calls complete and the finish reason is `tool_calls`.
- Logs only method, path, model, duration and status (tool mode adds `tools=N calls=K retry=0/1`, never
  prompt or argument text). Timeout per call: `--timeout` (default 300 s).
- Each call runs in a fresh private temporary directory (0700 on POSIX) that is removed afterwards, with
  `--safe-mode` when the installed CLI supports it: no `CLAUDE.md`, memory, hooks or settings (user or
  project) load, while the CLI login still works, so replies do not know your personal instructions.
  Older CLIs without `--safe-mode` fall back to `--setting-sources user` (no project or local settings, but
  your user-level `CLAUDE.md` and settings still load and can change replies); the gateway prints a note then.
- Startup is fail-closed: `claude --help` is probed once; if that fails the gateway exits with an error
  (it cannot tell whether `--safe-mode` exists, so your user `CLAUDE.md` might be sent) unless
  `--allow-unsafe` is given. Requests never probe again.
- At most `--max-concurrent` (default 4) `claude` processes run at once; more requests wait, then get 503.
  A timed-out call kills the whole process tree. Unexpected errors come back as JSON 500, a bad
  `Content-Length` as 400.
- The `claude` binary is looked up on `PATH` only, never in the current directory. Without a token the
  gateway prints a note at startup: any local process could then use it.
- A second gateway on the same port fails with "port N already in use" and a non-zero exit (on Windows the
  port is bound exclusively).

```bash
python3 scripts/claude_cli_gateway.py --port 4000 --default-model haiku

# second terminal
AI_REX_LITELLM__BASE_URL=http://127.0.0.1:4000 AI_REX_LITELLM__API_KEY=dummy AI_REX_LITELLM__MODEL=haiku python3 -m runtime
```

Or copy `scripts/ai-rex-claude-cli.example.yaml` to `~/.config/ai-rex/config.yaml` and start with
`--config ~/.config/ai-rex/config.yaml` (plain `ai-rex` reads the environment only, see `docs/AI-REX.md`).
