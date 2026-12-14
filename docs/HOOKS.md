# Hooks: host events for plug-ins

rex is a host: it publishes events, and any outside program (a guard, an audit log, a rules kernel) subscribes
without a change in rex. Two ways, one set of events and payloads:

* **in code**: `engine.subscribe([HookEvent.PROMPT], fn)`, `fn(context)` gets the payload in `context.payload`;
* **in the config**: `hooks.<event>` lists commands (argument list, no shell). The command gets the payload as one JSON
  object on stdin and starts in the workspace. Same entry shape as `pre_tool` / `post_tool`
  (`command`, `timeout`), see `ai_runtime_rex/core/hooks/commands.py`.

```yaml
hooks:
  pre_tool:      [{match: "bash|edit", command: ["python", "guard.py"]}]   # may block (below)
  model_changed: [{command: ["python", "audit.py"], timeout: 5}]
  stop:          [{command: ["python", "audit.py"]}]
```

## Events

| Event | Fires | Extra payload fields |
|---|---|---|
| `session_start` | the top-level loop is built | `source` ("startup") |
| `prompt` | a user prompt was accepted, before the model sees it | `prompt`, `turn` |
| `pre_tool` | a tool call is about to run (also when the gate denied it) | `tool`, `args`, `allowed` |
| `post_tool` | a tool call finished | `tool`, `args`, `ok`, `error` |
| `pre_compaction` | the context will be compacted (nothing fires when there is nothing to compact) | `trigger` (auto or manual), `tokens_before`, `messages_before`, `threshold` |
| `post_compaction` | the context was compacted and the start context put back | `trigger`, `tokens_before`, `tokens_after`, `messages_after`, `threshold` |
| `model_changed` | the model really changed: `/model` (JSONL bridge, `Agent.set_model`) or a resumed session started with another model; the same model again and the start flag are no change | `from_model`, `to_model`, `source` (command or resume; `config` is reserved, no config reload exists yet), `window`, `threshold` |
| `stop` | the session ends (`loop.stop()`, `Agent.close()`, the end of the JSONL bridge; a library registers no exit hook, so a host calls `stop()` itself) | none |

Every payload also has: `event`, `host` ("rex"), `session_id`, `agent_id` and `role` (both null for the top-level
session), `cwd` and `model` (the model in use after the event). `agent_id` / `role` are what rex reports, not
authenticated; a guard treats null and unknown as the strictest profile. (The command-hook payload of `pre_tool` /
`post_tool` keeps its older fields `tool`, `args`, `cwd`, `session`, `mode` and now also has `host`, `agent_id`,
`role`, `session_id`.)

## Blocking

Only one place blocks: the **`hooks.pre_tool` command hook** (exit 2, or stdout `{"decision": "deny|ask|allow"}`,
errors follow `hooks.on_error`). Everything else only observes: in-code subscribers and `hooks.<event>` commands of
all other events cannot change the outcome; their return value and stdout are ignored. A subscriber that raises, or a
command that fails or times out, is logged (`logging`, logger `ai_runtime_rex.core.hooks`) and the turn goes on.

## Compaction and the start context

After every compaction (auto before a request, manual `/compact` = `loop.compact_now()`, JSONL command
`{"type":"command","name":"compact"}`) the session rules (AGENTS.md) are put back as the first message, built by
`startctx.build_start_context`, the same function that builds them into the system prompt at session start. A
previous copy is replaced, never piled up. Order: `pre_compaction`, messages replaced and start context restored,
`post_compaction`.

## Minimal subscriber

```python
from ai_runtime_rex.core.hooks import HookEngine, HookEvent

engine = HookEngine()                      # pass it as hook_engine= to create_agent_loop
def audit(ctx):                            # ctx.payload is the dict above
    print(ctx.payload["event"], ctx.payload["model"])
sub = engine.subscribe([HookEvent.MODEL_CHANGED, HookEvent.STOP], audit)
# ... sub.unsubscribe()
```

Tests: `tests/test_host_events.py`.
