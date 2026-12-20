<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-opus-5-5
Licensed under MIT License
-->

# rexlib

Stdlib-only building blocks for Python AI apps: chat messages, tools, OpenAI-compatible and Anthropic providers
(complete and stream), a small agent loop with limits and a tool policy, a model gateway (classes of models with
fallback, cooldown, daily cost caps, prices, audit events), SQLite storage for costs and audit, a container probe,
and a line-based prompt (`rexlib.cli`). No dependencies outside the Python standard library.

- Install: `pip install rexlib-py` (the import name is `rexlib`). Python >= 3.12. Status: **0.9.1**, still 0.x:
  names and behaviour may still change before 1.0.
- `import rexlib` loads no sub-module; public names are re-exported lazily and typed (`py.typed`).
- Promise: from 1.0 the names in `rexlib.__all__` (core and gateway) follow SemVer. `rexlib.cli` and the later
  agent tier, app kit and bridges stay 0.x (reachable by module name, may change in any minor release).
- Source, design notes, demos and tests: https://github.com/peterkokosharov/rex (folder `rexlib/`; demos in
  `rexlib/demos/`, the design in `docs/design/2026-11-29-rexlib-1.0.md`). The rex app, an AI coding assistant in
  the terminal, is built on it: its `rex rt` prompt is `rexlib.cli` with rex's tools and permission rules.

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

Streaming (step ST1): `provider.stream(request)` yields `ChatCompletionChunk`s for both wires; the last chunk
carries the finish reason and the usage when the server sends it (OpenAI only with `stream_options.include_usage`,
which is asked for; Anthropic input and cache tokens from `message_start`, output tokens from `message_delta`). A
stream without usage gives none, and `run()` then estimates (about 4 characters per token, `result.estimated`).
A body that ends before `[DONE]` / `message_stop` (and without a finish reason) is a `ProviderError` (`network`),
never a short answer. Event parsing (`rexlib.wire.sse`) handles CRLF, comments, multi-line data and events split
across reads, with a 4 MiB event and a 64 MiB body limit; the read timeout bounds every wait for the next bytes.
Closing the generator (or Ctrl-C while reading) closes the HTTP response.

```python
from rexlib import LoopHooks, RunOptions

result = run(chat, [ChatMessage.user("Tell a short story")],
             hooks=LoopHooks(on_token=lambda text: print(text, end="", flush=True)),
             options=RunOptions(stream=True))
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

The gateway starts with its configuration (step G1): model entries from presets or spelled
out, classes with free names whose order is the fallback order, prices in USD per million tokens. Every unknown key
is refused by name; `key_env` names the variable that holds a key and is read only by the router:

```python
from rexlib import GatewayConfig

config = GatewayConfig.from_dict({
    "models": {
        "sonnet": {"preset": "anthropic", "model": "claude-sonnet-4-5", "price": {"in": 3.0, "out": 15.0}},
        "local": {"preset": "ollama", "model": "llama3.1", "price": {"in": 0, "out": 0}},  # a capped class prices all
    },
    "classes": {"large": ["sonnet", "local"], "small": {"models": ["local"], "daily_cap_usd": 1.0}},
})                                       # or GatewayConfig.from_toml("gateway.toml")
print(config.targets(), config.models["sonnet"].price)  # cache prices default to 10 % / 125 % of "in"
```

Presets (`rexlib.PRESETS`): `anthropic`, `openai`, `openrouter`, `gemini`, `nvidia`, `ollama`, `kiko`, `cgw` (the
last two are rex's local proxies on 127.0.0.1); an app adds its own with `from rexlib import PRESETS, Preset` and
`presets={**PRESETS, "mine": Preset("openai-compatible", "https://llm.example/v1", "MINE_KEY")}`. A bad entry raises
`rexlib.ConfigError` (a `ValueError`; it names the place, never a key).

The `Gateway` routes a call by class name (or model id): the first model of the class that is not cooling down
serves it; on a retryable error (connect error, timeout, 408, 429, 5xx, Anthropic's 529) that model rests for
`cooldown` seconds (or the server's `Retry-After`) and the next one is tried; 400, 401/403 and broken answers
surface at once. A model whose `key_env` variable is not set at call time is skipped (the error names the
variable, never a value). Each successful call is charged to its class through a `Storage` (`record_cost`, USD
from `Price` x usage); a class's soft `daily_cap_usd` is checked before each call against what was spent since
local midnight in the configured `timezone`, and survives a restart when the storage is a file:

```python
from rexlib import ChatMessage, ChatRequest, CostCapExceeded, Gateway, GatewayOptions, open_storage, run

store = open_storage("sqlite:///~/.rex/rex.db")
with Gateway(config, GatewayOptions(storage=store)) as gateway:
    answer = gateway.complete("large", ChatRequest([ChatMessage.user("hi")]))
    result = run(gateway.provider("large"), [ChatMessage.user("1+2?")])   # any Provider consumer
    print(gateway.spent_today("small"), gateway.healthy("sonnet"))
```

Tests pass `GatewayOptions(providers={"sonnet": FakeProvider([...])}, env={...}, clock=FakeClock(...))`: no
network, no waiting.

Streaming through the gateway (step ST2): `gateway.stream(target, request)` (and `gateway.provider(target).stream`)
routes like `complete`, with fallback and cooldown only **before** the first chunk with output; the caller never
gets two half answers. After it, a failure ends the stream with `StreamInterrupted` (a `ProviderError` with the
upstream kind, the text passed on in `partial`, the model in `model`). The cap is checked before dispatch; cost
and the audit event (`streamed: true`) come at the end, from the stream's usage or estimated (`estimated: true`),
also for a stream that breaks or that the caller abandons (outcome `abandoned`, e.g. Ctrl-C, or a `break` at the
finish reason before the stream ended: read to the end to get `ok`). `StreamInterrupted.usage` is what was
charged, and `run()` counts it. `GatewayOptions(stream_deadline=600)` bounds a whole stream (default: no limit);
a stream that sends only keep-alive comments for longer than the read timeout fails with `timeout`:

```python
from rexlib import StreamInterrupted

try:
    for chunk in gateway.stream("large", ChatRequest([ChatMessage.user("Write a haiku")])):
        print(chunk.content or "", end="", flush=True)
except StreamInterrupted as broken:
    print(f"\n[cut after {len(broken.partial)} characters: {broken.kind}]")
```

The loop streams through a gateway the same way (step ST3): `run(gateway.provider("large"), messages,
hooks=LoopHooks(on_token=...), options=RunOptions(stream=True, prices=gateway.prices.for_target("large")))` gives the
same result, limits and audit as without streaming; a stream cut after output ends the run with `RunStatus.ERROR`
and `result.error` = `StreamInterrupted`; Ctrl-C closes the HTTP response, the gateway records the abandoned
attempt, and the `KeyboardInterrupt` propagates. A runnable offline example: `demos/gateway_streaming.py`
in the repository (`PYTHONPATH=. python demos/gateway_streaming.py` in the `rexlib/` folder).

Prices, costs and audit (step G3). `gateway.prices` (a `ModelPrices`) has one price per model and one per class at
its highest member price, so a loop's cost limit can check a conservative bound before it knows which model
serves; `gateway.meter` (a `CostMeter`) reads and writes the cost records, also for budgets of your own. Every
attempt (each model tried) leaves one `gateway.call` `AuditEvent`: target, class, model, provider, outcome,
tokens, USD, duration, error kind and status, never a prompt, an answer or a key. With a storage the events go to
`append_audit`; `JsonlAuditSink`, `LoggingAuditSink` or any callable can be passed instead:

```python
from rexlib import CostMeter, JsonlAuditSink, Limits, RunOptions

gateway = Gateway(config, GatewayOptions(storage=store, audit_extra=lambda request: {"user": "ann"}))
options = RunOptions(limits=Limits(cost_cap_usd=0.50), prices=gateway.prices.for_target("large"))
result = run(gateway.provider("large"), [ChatMessage.user("plan my week")], options=options)
print(store.query_audit(kind="gateway.call", user="ann", limit=10))
CostMeter(store).record({"scope": "user:ann", "usd": 0.02})          # a budget of your own
```

Use `gateway.prices.for_target(target)` for `RunOptions.prices`: a fixed price that never fails. A plain
`ModelPrices` needs `RunOptions.model` and is checked before the first call. `audit_extra` is the app's explicit
opt-in for further fields (a session, a user); a failing audit sink (or `notice`) never fails a call (the cost
ledger does: it is the record of money). A cap refusal leaves one `refused` event with `spent` and `cap`.
`JsonlAuditSink` creates its file owner-only (0o600), writes each line with one `os.write`, and expects one
writer process per file; rotating the file is the app's job.

Where does the runtime live? `detect_container()` answers like an old CGI User-Agent (Lynx or Netscape): the app
picks its renderer from the result and keeps one logic. Each value comes with its source; per field, arguments in
code win over a TOML file the app names, then `REX_CONTAINER` (`key=value;key=value`), then detection. Config and
variable are strict (a broken one is refused whole and shown as `Evidence("refused", reason, source)`); detection
reads only environment variables, a few small files and parent process names, never raises and needs no network or
subprocess. `embedded` is declared by the host app, never guessed. **These are hints: never use them for a security
decision** (whoever starts the process controls every source).

```python
from rexlib import detect_container

here = detect_container(channel="tui", config="container.toml")  # a missing file is skipped
print(here.os.system, here.host_app, here.mode, here.hints, here.channel, here.interactive)
print(here.source_of("host_app"))  # e.g. "detected: TERMINAL_EMULATOR=JetBrains-JediTerm"
print(here.to_dict())              # JSON-ready, evidence included
```

Values: `host_app` intellij, vscode, windows-terminal, conhost, apple-terminal, iterm, ssh, tmux, screen, unknown;
`mode` native, docker (any OCI container, Podman included), sandbox (Flatpak, Windows Sandbox), embedded; `hints`
wsl, ci, codespaces, flatpak, podman; `channel` tui, gui, web, cli (the default), embedded. Tests inject a
`rexlib.container.Probe` (environment, file reader, parent-process lookup, OS name, streams).

A prompt for any app (`rexlib.cli`, 0.x: reachable by module name, not promised): a line-based REPL over a
gateway, stdlib only, no curses. It streams answers, runs tools behind permission questions and knows `/help`,
`/tools`, `/cost` (today per class and this session), `/model NAME` (or `/class`), `/reset` and `/quit`. Ctrl-C
cancels an answer; a second Ctrl-C at the prompt (or Ctrl-D) quits. When `container.interactive` is false there
are no colours, each line read is echoed, and a tool call that would ask is denied. Keys are never printed.

`paste_input` (in `rexlib.cli`) is an `input_fn` that reads a multi-line paste as one prompt (bracketed paste, or
lines arriving within a few milliseconds; real terminals only).

Outside the 1.0 promise (import by module name, may change in any 0.x release): `rexlib.proc` (`kill_tree`,
`safe_which`, `drop_skip_env`: small process helpers) and `rexlib.textmask` (`mask_text`, `mask_deep`: masks
secret-looking values; it does NOT strip terminal escapes, `rexlib.cli.console.clean` does that).

```python
from rexlib import GatewayConfig, cli, detect_container

config = GatewayConfig.from_toml("gateway.toml")
cli.workflow(config, detect_container(channel="cli"), tools=[add],
             options=cli.CliOptions(policy={"add": "auto", "*": "ask"}, outward=frozenset({"fetch"})))
```

`policy` is a table `tool -> auto | ask | forbid` or a `ToolPolicy` (its `decide`); without one every tool asks.
Outward tools always ask and offer no "always"; "always" covers exactly the same arguments. The question shows the
whole call: long lines wrapped, runs of more than 8 blanks as `<N spaces>`, invisible Unicode characters as
`<U+XXXX>`; a call longer than 20 lines gets a warning with what is hidden, a `[v] view all` answer and no
"always". Control characters from the model, tools or servers never reach the terminal. Tests pass
`CliOptions(input_fn=..., output=io.StringIO(), gateway_options=GatewayOptions(providers={"m": FakeProvider([...])}))`.
In the rex app, `rex rt` (no arguments) is this prompt.

Tests live in the rex repository (`tests/test_rexlib_*.py`) and are not part of the wheel. `REXLIB_TEST_INSTALLED=1` runs them against an installed
rexlib instead of the checkout copy (CI does this with the built wheel).

Publishing notes (maintainers): a tag `rexlib-vX.Y.Z` starts `.github/workflows/publish-rexlib.yml`, which checks
the tag against `__version__`, builds, runs `twine check --strict`, a fresh-venv smoke test and the rexlib tests
against the built wheel, then publishes by PyPI trusted publishing (no stored token). The GitHub environment
`pypi` should list the owner as required reviewer, so every upload waits for one approval.

License: MIT (see `LICENSE`).
