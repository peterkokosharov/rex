# rex llmproxy: rex serves its models as an OpenAI-compatible endpoint

Status: design, 2026-12-13. Nothing is built; `rex llmproxy` today says "not implemented yet" and exits 2.
Owner request: `rex llmproxy [--port N] [--host 127.0.0.1]`; any client (another rex, goose, opencode, a script)
points at `http://127.0.0.1:N/v1` and uses the models rex is configured for. rex becomes a provider.
Owner rule: a THIN layer. No new HTTP server code. Target ~50 lines of new product code, hard limit 150.

## 1. What is reused (checked in the worktree and in kiko-src, 2026-12-13)

| Need | Reused piece | Where |
|---|---|---|
| HTTP server, routing, SSE, limits | `kikolib.server`: `App`, `App.route`, `App.before`, `App.after`, `Request.json`, `JsonResponse`, `StreamResponse`, `HTTPError`, `serve` (or `Server`), `max_body` (default 32 MiB), `max_connections` (64), `idle_timeout`, `drain_seconds`, `allowed_hosts`, built-in Host check and Origin refusal | shipped with rex (`apps/rex/lib/kikolib`, version 0.3.1) |
| Which models rex talks to | `GatewayConfig.from_toml(rt.parts.config_path())` and `Gateway(config)`; presets `kiko`, `cgw`, direct providers; fallback, cooldown, daily caps, cost meter | `rexlib.gateway`, `ai_runtime_rex/rt/parts.py` (the same file `rex rt` reads) |
| Calling a model | `Gateway.complete(target, ChatRequest)` and `Gateway.stream(target, ChatRequest)` (chunks, fallback only before the first output chunk) | `rexlib.gateway.router` |
| Request type | `rexlib.providers.ChatRequest(messages, model, tools, tool_choice, temperature, max_tokens, extra)`: takes OpenAI-shaped dicts directly and refuses credential-looking `extra` keys by itself | `rexlib/providers/base.py` |
| Names of models | `Gateway.targets()`: class names and model ids of `gateway.toml` | `rexlib.gateway.router` |
| Audit | `AuditEvent` per attempt, "never prompts, answers or keys"; `JsonlAuditSink` | `rexlib.gateway.audit` |
| SSE framing | `StreamResponse` takes an iterable of `str`; one `"data: " + json + "\n\n"` per chunk and a final `data: [DONE]` (`rexlib.wire.sse` is the parser side) | kikolib / rexlib |

Not used: `scripts/cgw/server.py` (277 lines, its own HTTP server, tied to one backend, the Claude CLI; it is the
reference for limits and loopback rules, which kikolib.server already carries) and kiko-lite's `app.py` (a whole
gateway with a keystore, management API and UI; far more than rex needs).

## 2. Decision: base on kikolib.server, nothing else

`rex llmproxy` = one `App` with three routes whose handlers call the `Gateway` rex already builds. kikolib is
already a rex dependency, so no new dependency, no copy of any server. If anything forces more code it is listed in
section 9.

## 3. Routes

| Route | Behaviour |
|---|---|
| `GET /health` | `{"status":"ok"}`, no auth (like kiko-lite; leaks nothing). |
| `GET /v1/models` | `{"object":"list","data":[{"id":<name>,"object":"model","owned_by":"rex"}, ...]}` from `Gateway.targets()`. |
| `POST /v1/chat/completions` | Body is OpenAI chat JSON. `model` must be one of the exposed names, else 404 `model_not_found`. `stream:true` returns `StreamResponse` of SSE chunks; else `JsonResponse` of the completion. `tools`, `tool_choice`, `temperature`, `max_tokens` map to `ChatRequest`; every other key goes to `extra`. |
| `POST /v1/messages` (Anthropic) | NOT in v1. rexlib has `wire.anthropic_messages` for the upstream side only, so a client-side translator would be new code. Revisit when a client needs it (open question 5). |
| anything else | 404 from `App` (kikolib answers it). |

Errors use the OpenAI shape `{"error":{"message","type","code"}}`. kikolib's `HTTPError` answers Anthropic-shaped
bodies by default; the handler catches `ProviderError` and `HTTPError` and answers the OpenAI shape itself (a few
lines, see section 9).

Embeddings, images, audio, `/v1/completions`: not offered (404).

## 4. Model names exposed

The names rex already uses in `gateway.toml`: classes first (for example `large`, the fallback group), then model
ids (`sonnet`, `gpt`). A client that asks for `large` gets rex's fallback and caps for free. The built-in default file
(`rt/gateway.toml`) gives the same list `rex rt` shows with `/model`. No alias table of its own; renaming a model is
done in `gateway.toml`. An unknown `model` is a 404, never a silent fallback to another model (the client must know
what it pays for).

## 5. Auth and exposure (owner's model, same as kiko-lite)

Two modes.

1. **Local (default).** Bind `127.0.0.1`. The token is required unless `--no-auth` is given. `--no-auth` is allowed
   ONLY on a loopback host; `--no-auth` with any other `--host` is refused at start (exit 2, one line). Without
   `--no-auth`, local mode still uses the token, so another local user or a browser page cannot use your keys.
   (Decision: auth stays ON by default even on loopback, as kiko-lite does; `--no-auth` is the explicit opt-out for
   one-user machines and quick scripts.)
2. **Remote.** `--host 0.0.0.0` (or a LAN address) REQUIRES the token; no switch turns it off.

Token details (a small helper, about 25 lines, shared with `rex mcp-server`, see its design):
- File `<rex state dir>/llmproxy-token` (the `state/` folder of the install, as in the man page FILES section),
  created on first start from `secrets.token_hex(32)` with `os.open(..., O_EXCL, 0o600)`. On Windows the file gets
  `icacls /inheritance:r /grant:r "%USERNAME%:F"` (guarded, skipped elsewhere); when permissions cannot be set the
  remote mode refuses to start, local mode warns.
- Env `REX_LLMPROXY_TOKEN` wins over the file (containers, CI).
- The same logic exists in kiko-lite (`management.token_for`) but not in kikolib, so rex cannot import it; the
  helper is a rex-side copy of ~20 lines. Candidate to move into kikolib later (note to the kiko owner).
- Client sends `Authorization: Bearer <token>` (also accepted: `x-api-key`, as kiko-lite does, so Anthropic-style
  clients work). `hmac.compare_digest` on bytes. Checked in an `App.before` hook; `/health` is exempt.
- The token is never printed, logged or put in an error. The ONE way to see it: `rex llmproxy --show-token`
  (prints the token and the file path, exits 0; no server started). First start prints only "token file created:
  PATH; show it with rex llmproxy --show-token".
- Failed auths: in-memory counter per client IP; 5 failures in 60 s gives `429` with `Retry-After`, for 60 s. Cheap,
  stdlib, ~10 lines.
- Upstream keys are never sent to clients and the client's key is never forwarded upstream. The client's bearer
  token only proves the client may use rex; upstream keys come from rex's config/env by NAME (`key_env`) as always.
  `ChatRequest` already refuses credential-looking `extra` keys; the handler also drops `Authorization` and any
  header the client sent (only the JSON body is used).

Host and browser rules: kikolib.server already refuses any request with an `Origin` header (403; so no CORS: no CORS
headers are sent and a browser page cannot use the endpoint), checks the `Host` header against loopback names (DNS
rebinding) and, on a non-loopback bind, against the bound address and `allowed_hosts`. rex adds `--allowed-host NAME`
(repeatable, passed as `allowed_hosts`). Nothing new to write.

TLS: kikolib.server has none (its docstring: "no TLS or HTTP/2"). Decision for v1: no TLS in rex. Remote use is
through an SSH tunnel (`ssh -L 4500:127.0.0.1:4500 host`, then the bind stays loopback) or a reverse proxy
(nginx, Caddy) that terminates TLS and forwards to the loopback port. Remote bind over plain HTTP is allowed (the
owner asked for it) but prints one warning: "the token and your prompts cross the network in clear text; use an SSH
tunnel or a TLS proxy". `--tls-cert/--tls-key` is cheap later (~8 lines: `ssl.SSLContext.wrap_socket` on the
server socket) but kikolib keeps that socket private, so it is a kikolib change, not a rex hack. The cluster design
(`2026-12-02-cluster-edition.md`) already plans TLS with a self-signed cert; reuse that module when it exists.

## 6. Limits

- Body: `App(max_body=1 MiB)` is plenty for chat JSON; large contexts need more, so `--max-body-mb` (default 8,
  kikolib default is 32).
- Concurrency: `max_connections` default 8 (kikolib default 64 is for a gateway). Each request holds one thread and
  one upstream call. Excess connections are refused with 503 by kikolib.
- Timeouts: upstream timeouts are the gateway's own (`connect_timeout`, `read_timeout` in `gateway.toml`);
  `idle_timeout` of kikolib closes silent client connections. A client that disconnects mid-stream stops the
  upstream read (kikolib closes the `chunks` iterator; `Gateway.stream` records the abandoned stream and its cost).
- Cost: rex's daily caps and cost meter apply because the call goes through `Gateway`; a capped class answers 429
  `CostCapExceeded` to the client.
- Drain: `serve(..., drain_seconds=30)` finishes running streams on Ctrl-C / SIGTERM.

## 7. Logging

One line per request through `App.after`: time, client IP, method, path, status, seconds, model name, token counts
if known. NO prompts, no answers, no keys, no headers (default and only mode in v1). The gateway's own audit events
(`gateway.call`, which never carry prompts or keys) go to rex's existing sink. A debug flag that logs bodies is not
planned (prompts are the owner's private data).

## 8. llmproxy versus simply running kiko-lite

| | `rex llmproxy` | kiko-lite |
|---|---|---|
| Models | exactly what rex is configured for NOW: `gateway.toml` classes, direct providers, the Claude CLI gateway (cgw), also kiko itself as one upstream | what kiko's backends define |
| Keys and fallback | rex's: env names, daily caps, cost meter | kiko's keystore, management API, UI |
| Weight | one short command, no state besides the token, stops with rex | a service with install, tray, keystore |
| Use it when | one machine, quick: point goose/opencode/a second rex at the models rex already has; share your rex's configuration with a script | a shared, always-on gateway for several tools or users, with a managed keystore |
| Chain | rex llmproxy can sit in front of kiko (kiko is just an upstream preset); do not put kiko in front of llmproxy for the same models (two hops, two logs) | |

Rule of thumb: kiko-lite is the infrastructure, `rex llmproxy` is a convenience of an already configured rex.

## 9. Code budget and what forces more

New product code (estimate, lines): handler for chat (build `ChatRequest`, call, map result, SSE generator) 25;
models + health 8; auth `before` hook with compare, 429 counter 14; token helper 22 (shared); CLI wiring in
`ai_runtime_rex/cli/llmproxy.py` (argparse, `--show-token`, refuse `--no-auth` on non-loopback, `serve`) 25;
OpenAI-shaped error mapping 10. Total ~100, over the ~50 ideal because of auth and error mapping; none of it is
server code. What forces it: (a) auth/token is not in kikolib; (b) kikolib errors are Anthropic-shaped; (c)
`ChatCompletion` and `ChatCompletionChunk` to dict: `dataclasses.asdict` if they are dataclasses, otherwise 3 lines each.
To verify in S1: the exact field names `ChatCompletion.choices` / chunk `choices` already match OpenAI JSON
(they are parsed from it, `ChatCompletion.from_dict`, so a round trip should be a no-op).

Platform: pure stdlib and kikolib, which already supports Windows (`kikolib.winhttp`, `posix` helpers), Linux and
macOS; only the token-file permission step differs (chmod versus icacls), isolated in the helper.

## 10. Test plan (fake upstream, no network, no keys)

1. Unit: token helper (creates 0600, reuses, env wins, `--show-token` output), constant-time compare used,
   failed-auth counter gives 429 after 5 and recovers.
2. Fake upstream: a local `kikolib.server.App` OpenAI server on an ephemeral port, or `rexlib.testing.FakeProvider` via
   `GatewayOptions(providers={...})` (the way rexlib's own tests do it). A `gateway.toml` in `tmp_path` points to it.
3. Routes with a real client socket (`urllib`): `/health`, `/v1/models` lists classes and ids, chat non-stream, chat
   stream (assert `data:` lines and the final `[DONE]`), tools passthrough, unknown model 404, bad JSON 400, body
   over cap 413, no/wrong token 401, `x-api-key` accepted, `Origin` header 403, wrong `Host` 403.
4. Refusals: `--no-auth --host 0.0.0.0` exits 2; `--host 0.0.0.0` creates the token and requires it.
5. Secrets: upstream key present in env; assert it appears in no response, no log line, no error; client's bearer
   never reaches the fake upstream (the fake records its headers).
6. Stream abort: client closes mid-stream; fake upstream sees the close; server still serves the next request.
7. Drift tests (exist): help/man/README/WINDOWS.md keep equal to `launch.STATUS`.
8. Windows and Linux CI legs run the same tests (icacls step skipped where not Windows).

## 11. Step plan for a writer

- S0: this design reviewed by the owner; answers to section 12.
- S1: `ai_runtime_rex/cli/netauth.py` (token file, compare, failed-auth counter) with tests; shared with mcp-server.
- S2: `ai_runtime_rex/cli/llmproxy.py`: App, `/health`, `/v1/models`, chat non-stream, auth hook; tests with fake upstream.
- S3: streaming SSE, client-abort test, OpenAI-shaped errors, limits, logging line; tests.
- S4: CLI wiring in `launch.py` (`llmproxy` leaves `PLANNED`; STATUS becomes "works"), `--show-token`, `--no-auth`
  refusals, `--allowed-host`, `--max-body-mb`; help text, man page, README, WINDOWS.md, drift tests.
- S5: live check with a real second client (rex rt with `base_url` at the proxy, goose or curl) on Windows, then
  Linux; Haiku-class runbook ("step, command, check, if-not").
- S6: independent review (Opus), then release note in CHANGELOG.

## 12. Open questions for the owner

1. Token required even on loopback by default (`--no-auth` to opt out): yes/no? (My choice: yes.)
2. Remote bind over plain HTTP allowed with a warning, TLS only via tunnel/proxy in v1: yes/no?
3. Expose classes (`large`) AND model ids as model names: yes/no?
4. Default concurrency 8 and body 8 MiB: yes/no?
5. Anthropic `/v1/messages` route later, only when a client needs it: yes/no?
6. Move the token helper into kikolib (kiko's code base) later so rex and kiko share it: yes/no?

Sources: `ai_runtime_rex/cli/launch.py`, `ai_runtime_rex/rt/parts.py`, `rexlib/rexlib/gateway/__init__.py`, `presets.py`,
`router.py`, `rexlib/rexlib/providers/base.py` (read 2026-12-13); `kikolib/server.py` 0.3.1 and
`C:/private/kiko-src/gateway/kikolib/server.py`, `kiko_lite/app.py`, `kiko_lite/management.py`, `docs/API-CONTRACT.md`
(read-only, 2026-12-13); `scripts/cgw/server.py` (not opened line by line; size and role taken from the file list);
`docs/design/2026-12-02-cluster-edition.md` (TLS plan).
