<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-sonnet-5-5, claude-opus-5-5
Licensed under MIT License
-->

# Agent API (embedding)

`from ai_runtime_rex.api import Agent` runs the engine in-process. It installs no Ctrl+C handler, prints nothing and
writes no history file. It registers no atexit hook, except `tools="all"` with MCP servers configured (released by
`close()`). Known phase-1 item: importing the engine appends its `vendor/` folder to `sys.path`. Later it moves to `lib_runtime_rex` (same names).

```python
from pathlib import Path
from ai_runtime_rex.api import Agent

agent = Agent(model="sonnet", port=4000)            # or base_url="http://host:4000", provider="anthropic"
text = Path("report.txt").read_text(encoding="utf-8")
print(agent.run("Summarise in five bullets:\n\n" + text))

for chunk in agent.stream("Now in one sentence"):   # text chunks; events=True gives AgentEvent objects
    print(chunk, end="", flush=True)
```

- `tools=None` or `[]` (default): no tools, plain chat. `tools=["fileops", "bash"]` enables only those (globs allowed);
  `tools="all"` is the full coding set (call `agent.close()` or use `with Agent(...) as a:` to release MCP).
  Tools run in the Docker guard; pass `config_overrides={"cli.unsafe_local_tools": True}` to run them on the host
  (the Agent does not fall back by itself, unlike the `ai-rex` command).
- Permission questions are denied unless you pass `asker=` (an object with
  `ask(request) -> "allow_once" | "allow_always" | "deny"`; anything else denies).
- Configuration is the same environment as the `ai-rex` command (see `docs/AI-REX.md`); explicit arguments win.
- `agent.reset()` forgets the conversation; `agent.interrupt()` stops a running call; errors raise.
- `agent.set_model(name)` uses `name` from the next request on (the same switch as the JSONL `model` command)
  and returns the context status against the new model's window; an empty name raises `ValueError`.
  `agent.context_usage()` returns that status now: `{"used", "limit", "percent", "model", "source"}`, the
  values of the `context` event without its one-time `warning` flag. The switch takes effect between turns:
  called while a turn runs (e.g. from a UI thread during `stream()`), it is applied when that turn ends and
  returns the status computed for the coming model; the running turn keeps its model. Both calls may block once
  per new model (the gateway's context-window probe, up to about 6 s, then cached), so a UI calls them off its
  UI thread.
- `agent.status()` returns a plain dict for a status line or a doctor: `model`, `base_url` (user info masked,
  no query), `tools_mode` (`local` / `guard` / `sandbox`), `shell` (`{"name", "path"}` of the local shell, or
  None), `allow_buffer` (`{"entries", "size"}`, or None when off) and `max_steps`. It never contains a key
  (`base_url`: query dropped, everything before the last `@` masked, `<invalid url>` when unparsable).
- `agent.list_models()` returns the model ids the backend offers (`GET <api base>/models`), for a model picker;
  `[]` when the client cannot list (the Anthropic adapter). It blocks on the network (call it off the UI thread)
  and raises `RuntimeError` on an HTTP failure.
- Tests can pass `llm_client=` (any object with `chat_completion`, e.g. `GatewayLLM(fake_chat, "m")`).

## Events (`stream(text, events=True)`)

Each item is an `AgentEvent(kind, text, name, args, result, data)`. The kinds are the engine's canonical names
(the same as the JSONL wire format of `ai-rex --jsonl`, except `permission_done`, which exists only in-process).

| kind | when | fields |
|------|------|--------|
| `token` | a chunk of answer text | `text` |
| `tool_start` | a tool call starts (after the permission check) | `name`, `args` (the model's arguments; loop-internal keys removed) |
| `tool_end` | a tool call ended (also for a denied or unknown tool) | `name`, `result` (`ToolResult`: `success`, `result`, `error`) |
| `permission` | the gate asks the `asker` (also the default deny) | `name` = tool, `text` = summary, `data` = the `PermissionRequest` fields (`id`, `tool`, `kind`, `summary`, `detail`, `args`, `rule`, `reason`, `remember`, `remember_folder`, `detail_format`); `detail` is cut at 20 000 characters with a `... (truncated)` line, `detail_format` is `diff` (a unified diff, e.g. the edit preview) or `text` |
| `permission_done` | the asker answered (in-process only) | `name` = tool, `data` = `{"id", "decision"}`; a failing asker gives `deny` |
| `context` | after each `final` / `error` | `data` = `{"used", "limit", "percent", "model", "source"}` plus `"warning": True` the first time the warning percentage is reached |
| `notice` | an engine note that the CLI prints on stderr (allow buffer off or corrupt, AGENTS.md not loaded, response truncated, context compacted, interrupted) | `text` = the note, `data` = `{"severity": "info" \| "warning"}` |
| `final` | the turn ended | `text` = the final answer (`[Interrupted by the user]` after a stop), `data` = the turn's tokens `{"input_tokens", "output_tokens", "estimated"}` (`estimated` = counted locally because the backend sent no usage) |
| `error` | the turn failed | `text` = the message |

Order: `permission` and `permission_done` come before the `tool_start` / `tool_end` of that call; `context` is
the last event of a turn, after `final` / `error`. It is missing when the context status cannot be computed, and
of course when the caller stops iterating early. A `notice` raised outside a stream (by the constructor, or
during `run()`) is held and comes first in the next stream (at most 100 are kept); one raised while a closed
stream winds down is dropped, and `interrupt()` between turns gives no notice. `Agent` never prints these
notes on stderr. Hooks, MCP, guard and trust messages are not notices yet (architecture step 6).

A UI asker: `ask(request)` runs on the engine's worker thread, after the `permission` event is queued. The usual
pattern is that `ask` waits on a per-request slot (a `queue.Queue` or an `Event` plus a value) keyed by
`request.id`; the UI shows the dialog when it reads the `permission` event and puts the answer into the slot with
the same id. The asker **must stop waiting** when the turn is stopped or the stream is closed (answer `deny`):
closing the stream (`break`, `close()`) interrupts the loop and then joins the worker, so an asker that waits
forever makes that join wait forever. Wire your stop / close path to wake it (e.g. a cancel `Event` the asker also
waits on). The answer is passed to the gate unchanged: only the strings `allow_once`, `allow_always`,
`allow_always_folder` (or values equal to them, e.g. a `str` enum) allow; anything else denies.

Generic names (`TODO-WEB-UI.md`) map 1:1: `tool_call` = `tool_start`, `tool_result` = `tool_end`,
`permission_request` = `permission`, `end` = `final` or `error`.
