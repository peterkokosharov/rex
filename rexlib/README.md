<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-opus-5-5
Licensed under MIT License
-->

# rexlib

Stdlib-only building blocks for AI apps: chat messages, tools, model providers, a small agent loop and a model
gateway (routing, fallback, cost caps, audit). Status: **0.9.0.dev0**: messages, tools and the OpenAI Chat and
Anthropic Messages providers are in; the other modules move in from the rex engine step by step (design: `docs/design/2026-11-29-rexlib-1.0.md` in the rex
repository).

- Install: `pip install rexlib-py` (the import name is `rexlib`).
- Python >= 3.12, standard library only; the gateway and agent tiers also need `kikolib` >= 0.3.1, < 0.4 (not bundled).
- `import rexlib` loads no sub-module; public names are re-exported lazily.
- Stability: from 1.0 the names in `rexlib.__all__` (core and gateway) follow SemVer; the agent tier, app kit and
  bridges stay 0.x and are reachable only by module name.

```python
from rexlib import ChatMessage, ChatRequest, OpenAIChat

chat = OpenAIChat("https://api.openai.com/v1", "sk-...", "gpt-4o-mini")
print(chat.complete(ChatRequest([ChatMessage.user("Say hi")])).message.content)
```

The loop with a tool, limits and a policy, tested without network:

```python
from rexlib import ChatMessage, Limits, RunOptions, ToolPolicy, function_tool, run
from rexlib.testing import FakeProvider, reply, tool_call

@function_tool
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b

fake = FakeProvider([reply(tool_calls=[tool_call("add", a=1, b=2)]), "3"])
options = RunOptions(limits=Limits(max_turns=5), tool_policy=ToolPolicy(decide=lambda call, args: "allow"))
result = run(fake, [ChatMessage.user("1+2?")], [add], options=options)
print(result.status.value, result.text)  # complete 3
```

Costs, audit events and sessions go through a small `Storage` protocol; SQLite (stdlib) is built in, other
backends plug in through a `name -> factory` table and must pass `rexlib.storage.contract.run_contract`:

```python
from rexlib.storage import open_storage

with open_storage("sqlite:///~/.rex/rex.db") as store:      # or "sqlite://:memory:"; leaving closes it
    store.record_cost({"scope": "large", "usd": 0.012, "model": "m1"})
    store.append_audit({"kind": "gateway.call", "session": "s1", "outcome": "ok"})
    print(store.spent("large", since=0.0), store.query_audit(kind="gateway.call", limit=20))
```

Audit events come back in append (insertion) order, never sorted by their `ts`; `limit=N` gives the newest N,
still in append order.

Tests live in the rex repository (`tests/test_rexlib_*.py`) and are not part of the wheel.

License: MIT (see `LICENSE`).
