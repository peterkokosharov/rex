<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-opus-5-5
Licensed under MIT License
-->

# rexlib changelog

## 0.9.1 (2026-12-20)

First non-alpha release (still 0.x: the 1.0 stability promise is not given yet). Standard library only, no
dependencies.

**New modules.** Neither is in `rexlib.__all__` (checked), so neither is part of the future 1.0 promise; import them
by module name (`from rexlib.proc import kill_tree`); they may change in any 0.x release.

- `rexlib.proc`: small process helpers moved from `ai_runtime_rex`. Public names: `SKIP_ENV`, `SAFE_GIT_FLAGS`,
  `drop_skip_env(env)` (copy of an environment without the skip-permissions variable), `popen_group_kwargs()`,
  `kill_tree(proc)` (taskkill /T on Windows, the process group elsewhere; the group kill is skipped for pid <= 1, so
  `killpg(1)` can never be sent), `safe_path_entries(exclude)` and `safe_which(name, exclude)` (PATH search that
  never finds a binary in the current directory or an excluded directory).
- `rexlib.textmask`: masks secret-looking values in text and data (`NAME=value`, JSON fields, Authorization and
  Bearer values, key/token flags, PEM blocks, URL credentials, well-known token shapes). Public names:
  `mask_text`, `mask_bounded`, `mask_deep`, `mask_url_credentials`, `is_secret_key`, `maskable` (named `clean` before; it only tests whether a span may be masked), plus constants such as
  `SECRET_WORDS`. A guard rail, not a guarantee; a span that would hide a shell command is left unmasked. `textmask` does NOT strip
  terminal escapes or control characters (that is `rexlib.cli.console.clean`).

**Changes since 0.9.0a1.**

- `rexlib.proc.kill_tree` does nothing for a process that was already reaped (`proc.poll()` is not None): its pid may
  have been reused by an unrelated process group.
- `rexlib.tools.base`: the first line of a bash summary goes through the same control-character badges as `cwd` and
  `env` (a `\r` or escape in a command cannot rewrite the line).
- Development status classifier: Beta.
- `rexlib.tools.base`: permission cards show more, not less. Argument values in "other arguments" are no longer cut
  at 80 characters. Only the app's own keys (`INTERNAL_ARGS`: `_role`, `_agent_id`) are hidden; any other key,
  including a model-supplied `_overwrite`, is shown. A control character in a bash `cwd` or `env` is shown as a
  visible `⟦U+XXXX⟧` badge (it could fake extra lines in the question). New `collapse_padding(text)` replaces
  runs of 3+ blank lines and 40+ spaces or tabs with a badge (`⟦400 blank lines⟧`); the bash summary line uses it
  before it is clipped, so padding cannot push a command out of sight.
- `rexlib.cli`: new `paste_input`, an `input_fn` that reads a multi-line paste as one prompt (bracketed paste, or
  lines arriving within a few milliseconds; real terminals only). Added to `rexlib.cli.__all__`. The default
  `input_fn` is unchanged.
- `rexlib.providers.transport.is_loopback`: an IPv4-mapped IPv6 loopback address (`::ffff:127.0.0.1`) now counts
  as loopback.

## 0.9.0a1 (2026-11-30)

First public pre-release (alpha) on PyPI as `rexlib-py`; `import rexlib`. Python >= 3.12, standard library only,
no dependencies.

**What is in.** Chat messages and tool calls (OpenAI shape), tools (`Tool`, `function_tool`, `ToolRegistry`), the
OpenAI Chat Completions and Anthropic Messages providers (complete and stream, safe SSE parsing), the agent loop
`run()` (hooks, limits, tool policy, streaming, cost limits), the model gateway (classes with fallback and
cooldown, keys read from named variables at call time, daily cost caps, prices, cost meter, audit events and
sinks, streaming with fallback before the first chunk), storage (SQLite, a contract suite for other backends), the
container probe (`detect_container`, hints only), test doubles (`rexlib.testing`) and a line-based prompt
(`rexlib.cli`). The prompt asks before a tool runs and shows the whole call: long lines wrapped, long runs of
blanks and invisible Unicode characters shown as markers, and when a call is too long to show, a warning, a
`[v] view all` answer and no "always". Text from models, tools and servers is printed without terminal control
sequences.

**What is promised.** The names in `rexlib.__all__` (everything above except `rexlib.cli`, `rexlib.testing` and
the sub-module helpers) are the planned 1.0 API; until 1.0
they may still change, after 1.0 they follow SemVer. **0.x:** `rexlib.cli` (reachable as `from rexlib import cli`,
not in `__all__`) may change in any minor release.

**Known limits.** No HTTP proxy server (the gateway is in-process), no cheapest-capable routing, no agent tier
(context, sessions, MCP, built-in tools) yet; usage-based routing strategies are not planned for 1.0. Gemini and
others only through their OpenAI-compatible endpoints. `detect_container` gives hints, never security decisions.
A Ctrl-C-cancelled turn in `rexlib.cli` drops the tools that already ran from the conversation (their effects on
disk stay).

### Development log (0.9.0.dev0, before the release)

- Permission question hardening (re-audit I1, I2, N3, N4, N6): long lines are wrapped, runs of more than 8
  blanks shown as `<N spaces>`; when lines are still hidden a warning gives the hidden lines and characters,
  `[v] view all` prints everything and asks again, and "always" is not offered (an "a" where it is not offered
  denies, also for outward tools); the summary says when the full text follows or was clipped. Format characters
  (Unicode Cf), U+2028/U+2029 and tag characters show as `<U+XXXX>` in summaries and details
  (`rexlib.cli.render`); tokens lose only the bidi controls. `default_describe` lists every other argument of
  bash and fileops calls. The rex rt banner cleans model names. Tests can run against an installed wheel
  (`REXLIB_TEST_INSTALLED=1`), the publish workflow runs the rexlib tests on the built wheel before uploading.

- Release prep (pre-release audit B3, B4, I1-I5): `py.typed`; version 0.9.0a1; PEP 639 license metadata,
  classifiers, project URLs, keywords; kikolib dropped from the runtime dependencies (no module imports it);
  `ConfigError`, `LedgerError`, `StorageError`, `ContainerError` and `Preset` join `__all__`; `rexlib.cli.__all__`
  equals its 0.x snapshot; README intro for PyPI readers; tools file headers unified.
- `rexlib.cli` security fixes (pre-release audit): "always" is keyed on the tool and its full arguments (sorted
  JSON), never on the display summary, so `git status` approved once no longer covers `git status` plus a hidden
  second line; control characters (C0 except TAB/LF, DEL, ESC, C1) are removed from every outside text before it
  is printed (`rexlib.cli.console.clean`): tokens, tool summaries and details, server errors, notices; the
  permission question shows the call's full detail (`Tool.describe(args)[1]`, 20 lines of 200 characters, then
  "(N more lines)"); an exception in a turn or command is one `Error: <Type>` line; Ctrl-C at a permission
  question cancels the whole turn (EOF still denies).

- `rexlib.cli` (0.x, not in `__all__`; `from rexlib import cli`): a line-based prompt over a gateway.
  `workflow(config, container, *, tools=(), options=None) -> int` and `CliOptions` (policy, outward, storage,
  gateway_options, target, system, prompt, input_fn, output, limits, stream). Streams answers through
  `gateway.provider(target)` and `run(stream=True)`; slash commands `/help`, `/tools`, `/cost`
  (`Gateway.spent_today` per class, this session), `/model` = `/class`, `/reset`, `/quit` = `/exit` = `/q`;
  permissions from a `ToolPolicy.decide` or a table `auto | ask | forbid` (default: every tool asks), outward
  tools always ask, "always" lasts for the session, nothing is asked when not interactive (denied); Ctrl-C cancels
  the answer (the turn leaves the history, the stream is closed), a second Ctrl-C at the prompt or EOF quits; no
  colours and an echo of each line when not interactive; keys never printed. New app tier in the rules test
  (`cli`, `app`: may import every tier, imported by none). `rex rt` with no arguments now runs it.

- ST1-ST3 review fixes (independent Opus review): both providers turn a stream chunk of a shape no server sends
  (`usage` not an object, a `delta` list, `choices` not a list of objects, an Anthropic `message` string, a
  block without `index`) and event data that is not a JSON object (a NUL byte, a cut object; OpenAI used to skip
  it silently) into `ProviderError` `bad_response`; `ChatCompletionChunk.from_dict` validates `choices`, `delta`
  and `usage`. The gateway counts an unreadable chunk as an `error` (fallback before output), never as
  `abandoned`. `StreamInterrupted` gains `usage` and `estimated` (what the gateway charged), and `run()` adds the
  usage of a stream broken after output to `RunResult.usage` / `cost_usd` (`estimated` set); for a direct
  provider stream it estimates from the partial text; a failure before any text still costs nothing.
  `StdlibHttp` splits lines on LF, CRLF and a lone CR as data arrives (`read1`), so CR-only streams are
  incremental and a CRLF split across reads is one line end. Time rules for streams (`guard_lines`): no data
  event within the read timeout raises `timeout` even while comment keep-alives arrive, and the provider
  attribute `stream_deadline` (seconds, default None; `GatewayOptions.stream_deadline` sets it on the providers
  the gateway builds) bounds a whole stream. `Gateway.stream` checks the cap and takes the model order again on
  the first `next()`. An interrupt before any chunk arrived is charged 0 (`estimated: false`). Documented: a
  consumer that breaks at the finish reason without draining the stream abandons it.
- Loop streaming through a gateway (step ST3): `run(gateway.provider(target), ..., options=RunOptions(stream=True))`
  works end to end (fallback before the first chunk, `on_token`, tool turns, the cost limit and the audit as
  without streaming; tested side by side). A stream cut after output ends the run with `RunStatus.ERROR` and
  `RunResult.error` = `StreamInterrupted`; Ctrl-C in `on_token` or while reading closes the stream and the HTTP
  response, the gateway records an `abandoned` attempt, and `KeyboardInterrupt` propagates. No loop code change
  was needed; the contract is documented in `rexlib.loop`. Demo 17 `demos/gateway_streaming.py` (offline, run by a
  test). The test server's recording HTTP backend moved to `tests/fakes/http_server.py` (`RecordingHttp`).
- Gateway streaming (step ST2): `Gateway.stream(target, request) -> Iterator[ChatCompletionChunk]`, and
  `Gateway.provider(target).stream` now routes instead of raising `unsupported`. Target, cap
  (`CostCapExceeded`, one `refused` event) and keys are checked at the call; the first model is called on the
  first `next()`. Chunks are held back until the first one with output (text, a tool call, a reasoning field);
  until then a retryable failure cools the model down and the next one is tried, as in `complete`. After it, a
  failure raises `StreamInterrupted` (new in `rexlib.__all__`: a `ProviderError` with the upstream kind, status,
  `retry_after` and `detail`, `partial` = the text passed on, `model`, `__cause__` = the upstream error) and a
  retryable one cools the model down; no other model is tried. Cost and one audit event per attempt
  (`streamed: true`) at the end, from the stream's usage or estimated at 4 characters per token
  (`estimated: true`), for a complete (`ok`), broken (`error`) or abandoned stream (new outcome `abandoned`: the
  generator was closed, or Ctrl-C / another exception arrived while streaming; the upstream is closed first). A
  `ProviderError` before the first chunk costs nothing. A ledger failure ends a complete stream with
  `LedgerError`; after a broken or abandoned one it goes to `notice` and never hides the original outcome.
  `rexlib/gateway/stream.py` and `rexlib/gateway/attempts.py` (the attempt record, request preparation and the
  "every model failed" error, moved out of `router.py`).
- Streaming in the core (step ST1): `rexlib.wire.sse.sse_events(lines, *, max_event_bytes, max_total_bytes)`
  (WHATWG event-stream rules: CRLF and CR-only line ends, comments, multi-line data, `id`/`retry` ignored, one
  space after the colon dropped; 4 MiB per event and 64 MiB per body, else `ProviderError` `bad_response`), used by
  both wires; `OpenAIChat.stream` now joins multi-line data. Anthropic usage fixed: the last chunk carries a usage
  only when the stream sent one (before, a stream without usage reported 0 input and 0 output tokens, so nothing
  was estimated), and each usage field keeps the highest value seen in `message_start` and `message_delta`
  (newer API versions send cumulative input and cache counts in `message_delta`; an empty `message_delta` usage
  used to reset the output count to 0). A body that ends with neither `[DONE]`/`message_stop` nor a finish
  reason raises `ProviderError` (`network`, retryable) instead of looking like a complete short answer
  (`events_to_chunks(..., strict=True)`; the pure function stays lenient by default). `FakeProvider.abandoned`
  counts streams closed before their end. The test server streams raw bytes and pauses (split events, read
  timeouts).
- `rexlib.gateway` (step G3): `ModelPrices(models, classes=None, *, aliases=None)` with `from_config(config)`,
  `price(name)`, `cost(usage, model)`, `for_target(target) -> TargetPrice`, `names()`: one price per model id and
  one per class at its highest member price field by field (None when a member is unpriced), upstream model
  names as aliases (highest price when shared); unknown or unpriced names are a `ValueError` in `cost` and
  `for_target`. `CostMeter(storage, *, clock, timezone)` with `charge`, `record`, `spent(scope, since=None)`,
  `day()`, `check(scope, cap)`: the G2 cost records, now also readable and writable by apps; the `Gateway`
  charges and checks caps through `Gateway.meter` with the prices of `Gateway.prices`. Audit: `AuditEvent`
  (frozen; kind `gateway.call`; `ts, target, class_name, model, provider, outcome, ms, status, error`, four token
  counts, `usd, streamed, estimated, priced, extra`; `to_dict()`), `AuditSink` (any callable taking an event),
  `StorageAuditSink`, `JsonlAuditSink`, `LoggingAuditSink`. The gateway sends one event per attempt to
  `GatewayOptions.audit` (default: `StorageAuditSink(storage)` when a storage is given, else none);
  `GatewayOptions.audit_extra(request) -> mapping` is the app's explicit opt-in for further fields (never over a
  standard field). Events never hold prompts, answers or keys. A failing sink never fails a call (`notice`, else
  a logged warning); a ledger failure after dispatch is audited (`outcome: ok`, `error: storage`) before the
  `LedgerError`. Loop: `RunOptions.prices` (a `rexlib.loop.PriceTable`, `cost(usage, model) -> USD`) as an
  alternative to `cost_fn` for `Limits.cost_cap_usd` (both = `ValueError`); it gets `RunOptions.model` first (a
  class name gives its bound), else the answer's model. `ModelPrices`, `CostMeter`, `AuditEvent`, `AuditSink`,
  `StorageAuditSink`, `JsonlAuditSink`, `LoggingAuditSink` join `rexlib.__all__`. Tests: `tzdata` joins the
  test requirements, so the daylight-saving day-boundary test runs on Windows.
- G3 review fixes (independent Opus review): a raising `notice` never fails a call (logged warning instead); a
  cost-cap refusal writes one audit event (`outcome: refused`, `error: cost_cap`, `class_name`, `spent`, `cap`,
  no model, tokens or `usd`; `AuditEvent` gains `spent` and `cap`, `model`/`provider` may be None);
  `RunOptions.prices` is checked before the first call (a `ModelPrices` without `RunOptions.model` is a
  `ValueError`; `for_target()` recommended) and a pricing failure after a call is an error `RunResult` with the
  history kept, never an exception out of `run()`; `JsonlAuditSink` resolves its path once, creates the file
  with mode 0o600 and writes each line with one `os.write` (one writer process per file; rotation is the
  app's job); JSON lines escape U+2028, U+2029, U+0085; `AuditEvent.extra` is deep-copied and frozen;
  `ModelPrices.price` takes the highest price when a name is both a model id and an alias.
- `rexlib.gateway` (step G2): `Gateway(config, options=None)` with `complete(target, request)`,
  `provider(target) -> Provider`, `targets()`, `healthy(model_id)`, `spent_today(class_name)`, `close()` and a
  context manager; `GatewayOptions(storage, clock, env, providers, http_backend, notice)`; `CostCapExceeded` (a
  `ProviderError` of kind `cost_cap`, never retryable, with `class_name`, `spent`, `cap`, `resets_at`);
  `cost_usd(price, usage)`, `day_bounds(now, tz)`. Routing: the models of the class that are not cooling down, in
  order; all of them in order when every one is cooling; a model id is served alone and charged to the first
  class listing it. Fallback only on retryable errors (each model at most once per call), cooldown =
  `max(cooldown, Retry-After)`; 400, 401/403, TLS and unparsable answers surface at once and cool nothing down;
  when every model failed the error names each model with its kind and keeps the last error's kind and status.
  Keys: `key_env` is read at call time (`gateway/keys.py` is the only gateway module that reads the environment;
  the rules test allows it); a model without its key is skipped, none left = `ProviderError` kind `auth` naming
  the variables, never a value; `notice` is told about missing keys at start. Requests get the upstream model
  name and `max_tokens` clamped to (or set to) `max_output`. Costs: `Storage.record_cost({scope: class, usd, ts,
  model, target, input/output/cache tokens, estimated, priced})` after each success, USD = `Price` (per million
  tokens) x usage, usage estimated at 4 characters per token when the answer has none; unpriced models cost 0
  (`priced: false`), and a class with `daily_cap_usd` must price every model (`ConfigError`). The soft daily cap is
  checked before dispatch against `Storage.spent(class, local midnight)` in `GatewayConfig.timezone`; without a
  storage the gateway keeps its own in-memory SQLite ledger. `Gateway.provider(target).stream` is not
  available until step ST2. `Gateway`, `GatewayOptions`, `CostCapExceeded` and `Price` join
  `rexlib.__all__`. `rexlib.testing.FakeClock` (callable, `advance`, `set`).
- G2 review fixes (independent Opus review): a model-id target is refused when ANY capped class listing it is
  spent and is charged to the first capped class listing it, else to the first class; `GatewayOptions.env` is
  left out of the `repr`; cooldowns run on a separate `GatewayOptions.monotonic` clock (`time.monotonic`; costs
  and the day boundary stay on the wall `clock`) and a shorter cooldown never cuts a longer one; a `StorageError`
  becomes `LedgerError` (a `ProviderError` of the new kind `storage`, not retryable, cause kept): before dispatch
  nothing is sent, after dispatch the paid answer is kept in `.completion` (so `rexlib.run`'s partial result
  still holds it in `result.error.completion`); `Gateway.provider(target).stream` raises a `ProviderError` of the
  new kind `unsupported` until ST2; `Retry-After` is also read on 529; `notice` warns when a capped class runs on
  the in-memory ledger; non-string `env` values count as missing. `ProviderError` gains `STORAGE` and
  `UNSUPPORTED`.
- `rexlib.container` review nit: an unknown key name in `REX_CONTAINER` or the config file is never echoed (it may
  be a pasted secret); the message gives its position (`unknown key at REX_CONTAINER entry 2 (not shown)`,
  `unknown key at config key 1 (not shown)`); the duplicate check runs after the key check, so only known names
  are ever shown.

- `rexlib.container` (core tier, stdlib + `ctypes`): `detect_container(*, channel=None, mode=None, host_app=None,
  interactive=None, config=None, probe=None) -> Container`, where the runtime lives. `Container` (frozen: `os`
  = `OsInfo(system, release, distro, machine)`, `host_app`, `mode`, `hints`, `channel`, `interactive`, `evidence`
  = tuple of `Evidence(field, value, source)`; `source_of(field)`, `to_dict()`; checks its own values). Precedence
  per field: code arguments > the TOML file `config` (top-level `channel`, `host_app`, `mode`, `interactive`; a
  missing file is skipped) > `REX_CONTAINER` (`key=value;key=value`) > detection. `load_config` and `parse_env` are
  strict (unknown keys, bad values, duplicates, empty entries, oversize input refused with `ContainerError`, a
  `ValueError`); `detect_container` refuses a broken source whole and records `Evidence("refused", reason,
  source)`; bad code arguments raise. Detection: `TMUX`, `STY`, `TERMINAL_EMULATOR=JetBrains-JediTerm`,
  `TERM_PROGRAM` (vscode, Apple_Terminal, iTerm.app), `WT_SESSION`, `SSH_CONNECTION`/`SSH_TTY`, parent process
  names (Linux `/proc`, Windows `CreateToolhelp32Snapshot` through `ctypes`), a Windows console without hints =
  `conhost`; `/.flatpak-info`, `/run/.containerenv` and `container=podman`, `/.dockerenv`, `/proc/1/cgroup`
  (docker, containerd, kubepods), `container=docker`, the Windows Sandbox user `WDAGUtilityAccount`;
  `WSL_DISTRO_NAME`, `CI`/`GITHUB_ACTIONS`, `CODESPACES`; `isatty` of stdin and stdout; `/etc/os-release`. No
  network, no subprocess (the `platform` module is avoided: on Windows it may start `cmd /c ver`), never raises,
  unknown = `"unknown"`; no raw environment value appears in a source ("CI is set"), refusals name the key,
  never the value; only regular files are read (`O_NONBLOCK` + `fstat`, a FIFO cannot block); a config that
  makes the TOML parser recurse too far is refused, not raised.
  `embedded` is only ever declared. Hints only, never for a security decision. Injectable `Probe` (env, platform,
  `read_file`, `parents`, `uname`, streams). `Container` and `detect_container` join `rexlib.__all__`; the rules
  test counts `container` as core and lets `container/probe.py` read `os.environ` (`Probe.real`).
- `rexlib.gateway` (step G1): `GatewayConfig(models, classes, timezone=None, cooldown=30.0, connect_timeout=10.0,
  read_timeout=300.0)` with `from_dict(data, *, presets=None)`, `from_toml(path, *, presets=None)` (stdlib
  `tomllib`) and `targets()`; `ModelConfig` (`provider` `anthropic` / `openai-compatible` / `fake` or a `preset`,
  upstream `model` defaulting to the id, `base_url`, `key_env`, `context`, `max_output`, `price`), `ClassConfig`
  (ordered model ids, either a list or `{models, daily_cap_usd}`), `Price` (USD per million tokens; `cache_read` /
  `cache_write` default to 10 % / 125 % of `in`), `ConfigError` (a `ValueError` naming the place),
  `resolve_timezone`. Strict: an unknown key at any level is refused by name; `key_env` must be a variable name
  and a refused value is never shown; a key over plain http to a non-loopback host or credentials inside a URL are
  refused; every model must be in a class, classes name only known models, a name cannot be both. Nothing reads the
  environment yet (the router does, step G2). `PRESETS` (read-only; apps pass an extended table): `anthropic`,
  `openai`, `openrouter`, `gemini`, `nvidia`, `ollama`, `kiko`, `cgw`, re-checked against the public provider
  documentation. `GatewayConfig` and `PRESETS` join `rexlib.__all__`; the rules test allows the type-only
  re-exports of `__init__.py` to name gateway modules (only with `TYPE_CHECKING = False` defined there).
  Review fixes: `key_env` is upper case (`[A-Z_][A-Z0-9_]*`) and may not start like a real key (`AIza`, `sk-`,
  `nvapi-`, `xai-`, `gsk_`); `ModelConfig`, `ClassConfig` (models become a tuple) and `Price` check themselves, so a
  directly built `GatewayConfig` is as safe as `from_dict`; an app's `presets=` entries are checked (type,
  provider, `key_env`, endpoint); fragments, backslashes, spaces and control characters in `base_url` are refused;
  `GatewayConfig` is not hashable (`__hash__ = None`); derived cache prices are rounded (no float noise).
- Dependency pin raised to `kikolib>=0.3.2,<0.4`.
- Every name of `rexlib.__all__` now type-checks when imported from the top level (`from rexlib import run,
  OpenAIChat, open_storage`): an `if TYPE_CHECKING:` block with explicit `X as X` re-exports; the runtime stays lazy
  (`TYPE_CHECKING = False` locally, so `import rexlib` still loads no other module).
- `rexlib.storage` (step DB1): `Storage` protocol (`append_audit`, `query_audit` with `kind`/`session`/`user`/
  `since`/`until`/`limit`, `record_cost`, `spent(scope, since)`, `save_session`, `load_session`,
  `delete_session -> bool`, `migrate`, `close`, and a context manager whose exit closes; plain JSON dicts, POSIX
  timestamps, `StorageError` for backend failures). Audit results are in append (insertion) order, never sorted by
  `ts`; `limit=N` returns the newest N, still in append order. `open_storage(url, *, backends=None)` with the
  read-only `BACKENDS` table (`sqlite`; apps pass an extended table, no global registration; the scheme must match
  `^[a-z][a-z0-9+.-]*$`, a URL `urlsplit` cannot parse or with a password is refused, errors never echo the URL).
  `SqliteStorage` (stdlib `sqlite3`; absolute paths or `:memory:` only, `?`/`#` refused in URLs; WAL checked,
  10 s busy timeout; `schema_version` table with forward `MIGRATIONS`, a newer schema or a non-empty foreign
  database refused; indexes on kind, session and user by time; parameterised queries only; new files `0o600` on
  POSIX; one locked connection safe across threads) and `rexlib.storage.contract` (`CHECKS`,
  `run_contract(factory)`), the suite every backend must pass. `Storage`, `SqliteStorage`, `open_storage` join
  `rexlib.__all__`.
- `rexlib.loop`: `run(provider, messages, tools=None, hooks=None, *, options=None) -> RunResult`, the small
  loop core (model call, tool calls, repeat). `LoopHooks` (`before_model(turn, messages)` may return `Stop`,
  `around_tool(call, proceed)` with `proceed` at most once and changed arguments decided again, `on_usage`,
  `on_token`), `Limits` (turns, input tokens, cost cap with `RunOptions.cost_fn`, `run_timeout` that also cuts
  tool timeouts, output tokens per call, tool timeout, result size, calls per tool, concurrent tools),
  `ToolPolicy` (enabled tools, `max_calls`, `timeouts`, a generic `decide(call, args)` returning a `Decision`
  allow/ask/deny, an `ask` callback), `RunOptions`, `RunResult` (text, status, messages as dicts, usage, cost,
  turns, tool decisions, reason, error, estimated), `RunStatus` (incl. `stopped`, `error`), `ToolDecision`.
  A provider failure returns the partial result with status `error`; calls without usage are estimated
  (characters / 4); missing or repeated tool call ids are fixed; unfinished tool calls of a cut answer are
  dropped; streaming keeps message-level vendor fields. Not yet used by rex's `AgentLoop` (step S14).
- `rexlib.testing`: `FakeProvider` (scripted answers, tool calls, exceptions, streams with mid-stream failures;
  tool call arguments split across deltas), `reply`, `tool_call`, `chunks_of`, `usage_dict`.
- Review fixes (providers, tools): a key is sent over plain http only to a loopback IP literal or exactly
  `localhost` (no longer `127.evil.example` or `evil.localhost`); errors and `repr` show URLs without user info
  and with credential-like query values masked; `Retry-After` is read on 429 and 503, capped at 3600 s, and
  nan/inf are ignored; new error kind `tls` (certificate verification failed, not retried); stream error events
  map string codes (`rate_limit_exceeded`, `invalid_api_key` ...) to kinds; a key resolver is called once per
  request; streamed lines are capped at 1 MiB; `deny=None` (new default) picks `DENY_LISTS["openai"]` for
  api.openai.com, which also strips `extra_content` inside `tool_calls`; `ChatRequest.extra` refuses
  credential-like keys. `function_tool`: `null` allowed for `T | None`, `"default"` and the enum `"type"` emitted,
  fixed-length tuples, positional-only parameters and invalid tool names refused.
- Dependency: `kikolib>=0.3.1,<0.4`, now `>=0.3.2` (the gateway and agent tiers; the core tier still imports only the stdlib).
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
