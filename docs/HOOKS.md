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
| `pre_tool` | a tool call is about to run (also when the gate denied it) | `tool`, `args`, `allowed`, `auto_allowed` (true when `--dangerously-skip-permissions` answered an ask itself) |
| `post_tool` | a tool call finished | `tool`, `args`, `ok`, `error` |
| `pre_compaction` | the context will be compacted (nothing fires when there is nothing to compact) | `trigger` (auto or manual), `tokens_before`, `messages_before`, `threshold` |
| `post_compaction` | the context was compacted and the start context put back | `trigger`, `tokens_before`, `tokens_after`, `messages_after`, `threshold` |
| `model_changed` | the model really changed: `/model` (JSONL bridge, `Agent.set_model`) or a resumed session started with another model; the same model again and the start flag are no change | `from_model`, `to_model`, `source` (command or resume; `config` is reserved, no config reload exists yet), `window`, `threshold` |
| `stop` | the session ends (`loop.stop()`, `Agent.close()`, the end of the JSONL bridge; a library registers no exit hook, so a host calls `stop()` itself) | none |

Every payload also has: `event`, `host` ("rex"), `session_id`, `agent_id` and `role` (both null for the top-level
session), `cwd` and `model` (the model in use after the event). `agent_id` / `role` are what rex reports, not
authenticated; a guard treats null and unknown as the strictest profile. (The command-hook payload of `pre_tool` /
`post_tool` keeps its older fields `tool`, `args`, `cwd`, `session`, `mode` and now also has `host`, `agent_id`,
`role`, `session_id`; the `pre_tool` command-hook payload also has `auto_allowed`, true when the permission rules asked and
`--dangerously-skip-permissions` is on, see [USAGE.md](USAGE.md#skipping-permission-prompts-dangerous).)

## Blocking

Only one place blocks: the **`hooks.pre_tool` command hook** (exit 2, or stdout `{"decision": "deny|ask|allow"}`,
errors follow `hooks.on_error`). Everything else only observes: in-code subscribers and `hooks.<event>` commands of
all other events cannot change the outcome; their return value and stdout are ignored. A subscriber that raises, or a
command that fails or times out, is logged (`logging`, logger `ai_runtime_rex.core.hooks`) and the turn goes on.

## Compaction and the start context

The start context is the AGENTS.md rules plus any text a `session_start` subscriber returned (a subscriber that returns
a string adds it; it is kept in `loop.extra_start_context`). One builder, `startctx.build_start_context`, puts it
into the system prompt at session start, and after every compaction (auto before a request, manual `/compact` in the
ai-rex REPL = `loop.compact_now()`, JSONL command `{"type":"command","name":"compact"}`) the same builder's text is
restored in the conversation: merged into the compaction note, so there is one user message, with a marker line.
A previous copy is replaced, never piled up. Order: `pre_compaction`, messages replaced and start context restored,
`post_compaction`.

In rex the system prompt travels with every request, so the rules are never lost; the re-injection exists for hosts
and plug-ins whose start context lives in the messages (what a `session_start` subscriber contributes must survive
a compaction the same way). The rules therefore appear twice after a compaction: once in the system prompt, once in
the note.

## Cost, privacy, where it runs

* Command hooks of the observe-only events run synchronously, one process each, default timeout 3 s (`timeout:` per
  entry; `pre_tool` / `post_tool` keep 10 s). Keep them short; a slow hook delays the turn.
* `prompt` and tool `args` / `error` in payloads are masked (`textmask`) and cut at 4000 characters per value. The
  `pre_tool` command-hook payload (the blocking contract) is unchanged.
* `rex rt` (the rexlib prompt) publishes no events; the ai-rex REPL, one-shot, the JSONL bridge and `api.Agent` do.
* The old `HookEngine.session_end()` is deprecated and publishes `stop` with a minimal payload; `HookEvent.SESSION_END`
  is an alias of `STOP`.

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
