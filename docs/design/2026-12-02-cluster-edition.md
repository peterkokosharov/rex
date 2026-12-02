# roni cluster edition: remote help on a local network (design)

Date: 2026-12-02. Author: claude-sonnet-5-5 (design only, no code). Repo `C:\private\rex`, branch
`refactor/ai-runtime-rex`. **V** = checked in the code or docs; **M** = from memory, to be checked by the stage that
depends on it. Owner's idea 2026-12-02. Related: [tools and plugins plan](2026-11-30-tools-and-plugins-plan.md)
(section 2.6, `rex tool serve`, stage 4), [guard copy mode](2026-12-01-guard-copy-mode.md),
[sub-agents plan](2026-11-30-subagents-plan.md), `docs/PROTOCOLS.md`, `docs/AI-REX.md` (MCP).

## 1. Goal and user story

A colleague has a problem on his machine. The owner (with Claude Code or roni on the owner's laptop) helps, and the
colleague stays in control the whole time.

1. The colleague starts `rex rt` (or `rex cli`) as a normal user and types `/share`. His screen shows
   `Listening on 192.168.1.23:49731  token K7Q2-M9XD-4TPA`. He tells the owner the address and token (voice, chat).
2. He says what he wants. The owner tells the orchestrator (Claude Code / roni on the laptop), which plans and
   runs the plan **on the colleague's machine** by calling tools served by the colleague's rex.
3. The colleague sees every call live in his terminal and can press **Ctrl+X** (kill switch) at any moment. Closing
   rex ends the link. His own permission rules and guard apply; nothing runs as admin or as a service.

Non-goals: no admin rights, no service/daemon/autostart, no internet or relay (LAN only; a VPN LAN counts), no
unattended mode (nobody at the keyboard = no listener), no file sync, no remote desktop, no multi-owner sharing,
no new permission system (reuse rex's).

## 2. Protocol choice

| Option | For | Against |
|---|---|---|
| **A. MCP streamable HTTP server in rex** | Claude Code connects with one line (**M**: `claude mcp add --transport http colleague http://IP:PORT/mcp --header "Authorization: Bearer TOKEN"`); the planner stays the orchestrator's model; rex already has the MCP client side incl. `HttpTransport` and tool-name rules (V: `core/mcp/__init__.py`), so the wire format is known; stdlib `http.server` is enough | rex has no MCP server yet (V: client only; the stdio server is planned in stage 4 of the tools plan); remote tools are single calls, so "plan/step" is the orchestrator's job |
| B. ACP | rex already has a server (V: `core/acp/server.py`) | ACP is editor-to-agent: the *colleague's* rex would run its own model and plan; wrong direction (we want the owner's planner to drive); stdio only; permission questions not mapped (V: denied at once) |
| C. Own JSON lines over TCP | total freedom, simple | Claude Code could not connect; a bespoke client is needed; no reuse |

**Decision: A.** MCP streamable HTTP, served by rex. Reasons: Claude Code is the main orchestrator and speaks it
natively; rex reuses its MCP tool model and the stage-4 `mcp_serve` code (one request handler, mounted on stdio
there and on HTTP here); stdlib only. roni/rex as an orchestrator-side client already works with `HttpTransport` (V)
plus a bearer header (V: `headers` with `${VAR}` expansion in `mcpServers`).

Wire details (**M**, check in stage 1 against a real Claude Code): one endpoint `POST /mcp`, JSON-RPC 2.0 body,
reply `application/json` (no SSE needed for our calls; a reply may also be a short SSE stream); methods
`initialize`, `notifications/initialized`, `tools/list`, `tools/call`, `ping`; `Mcp-Session-Id` header issued on
`initialize`; `GET /mcp` answers 405 (no server-initiated stream); `DELETE /mcp` ends the session. Cancellation:
the client sends `notifications/cancelled`; the server maps it to the running call's cancel event.

Start forms: **`/share`** inside a running `rex rt` (preferred: it is the colleague's own screen; permission prompts
and the watch stream are already there) and `rex serve --mcp` (headless variant for `rex cli`/tests; same code,
prints the same banner to stderr). `/unshare` or Ctrl+X stops it.

## 3. Pairing and transport security

- **Bind** to exactly one interface address (the colleague's LAN IP chosen from a numbered list, default the
  interface of the default route; never `0.0.0.0`; loopback only with `--loopback` for tests) and a **random
  port** (49152-65535, retried on conflict).
- **One-time token**: 80 bits from `secrets`, shown as `K7Q2-M9XD-4TPA` only on his screen, never written to the
  log, never in `argv` or in the environment of child processes, compared with `hmac.compare_digest`. "One-time" =
  valid for the first successful `initialize` only; that call binds the session id to the source IP. A second
  client, another IP, or a replay gets 401. 3 wrong tokens from one IP = the server closes.
- **Static-header problem (M)**: Claude Code sends the same configured header on every request, so it cannot swap
  the token for a session secret. Decision: after pairing the server accepts *token + session id + the paired IP*
  and rejects everything else. A sniffer on the segment could still replay token + session id from the same IP only
  by spoofing it; the allow-list and TLS (below) narrow that further. Clients that can swap (rex) may use a
  session secret later; not needed in v1.
- **Allow-list**: optional `/share --only 192.168.1.50` (the owner's IP); other source IPs get 403 before any
  parsing. Without it the first LAN host that presents the token pairs.
- **TLS: decision.** v1 is plain HTTP: on a LAN the realistic threat is a neighbour, not a state attacker, and a
  self-signed cert is the awkward part on the client side (**M**: Claude Code is a Node program; trusting a private
  cert means `NODE_EXTRA_CA_CERTS=cert.pem`; pinning a fingerprint is not offered). Exposure without TLS: a sniffer
  can read the token and act within the colleague's rules, while the colleague watches and can stop. Mitigations in
  v1: allow-list, short idle timeout, his ask rules, one call at a time. **Stage 3 adds optional TLS**:
  `/share --tls` makes an ephemeral self-signed cert. Stdlib `ssl` can serve it but cannot create it, so
  **decision: call the `openssl` binary if present, otherwise refuse `--tls` with a clear message**, no pip
  dependency. The SHA-256 fingerprint is shown on his screen; the owner compares it with the cert file (read aloud)
  and sets `NODE_EXTRA_CA_CERTS`. TLS is a recommendation for hostile networks, not a v1 gate.
- Everything dies with the process: no file holds the token, no persisted session, no auto-restart.

## 4. Tools exposed and the colleague's control

Served names (prefix as in the tools plan): `rex_read_file`, `rex_list_dir`, `rex_grep`, `rex_edit_file`,
`rex_write_file`, `rex_bash`, plus two message tools: `rex_say(text)` (shows a note on the colleague's screen, no
side effect) and `rex_plan(steps[])` (shows the numbered plan; he may press `n` to refuse it; advisory, the real gate
is per call). They are **the same tool implementations rex's own agent loop uses** (V: permission gate and guard sit
below them), not a second copy.

Per call, in order:

1. **Policy gate** = rex's normal permission engine: rules, hooks, mode defaults (V: reads allowed, writes and
   commands ask). The question appears **on the colleague's terminal** (the existing prompt); the MCP call blocks
   until he answers or the owner cancels. Deny returns an MCP tool error `denied by user`; the orchestrator sees
   it and re-plans. The remote side can never answer a question or add a rule: `always` is hidden for remote calls
   (only yes / no).
2. **Guard**: if the colleague runs rex with the guard (copy mode), `rex_bash`, `rex_edit_file`, `rex_write_file`
   run in the container copy like local calls; the diff/sync flow (copy mode section 3) is his review before
   anything touches the host. Without the guard the tools act on the host subject to the gate; the banner says
   `NO GUARD` and the `/share` text tells him so.
3. **Watch stream**: before and after each call a line on his screen (stderr, own colour):
   `[remote 14:02:11] bash: apt list --installed | grep foo` ... `[ok 0.4s, 1.2 KB]` or `[denied]` / `[stopped]`.
   Command text and path are never truncated for `bash`; output is shown truncated to 20 lines (full output goes
   to the log). Paths outside the workspace get a warning colour.
4. **Limits**: reads max 1 MB, bash default timeout 60 s (max 600 s), returned output max 256 KB, one call at a time
   (a concurrent one gets 429).
5. **Kill switch**: **Ctrl+X** (works also while a permission prompt is open) in order: cancels the running call
   (kills the process tree with `procutil`, V exists), rejects later requests with 503, closes the listener and all
   sockets, prints `Sharing stopped`. Closing rex does the same. Ctrl+C stays rex's normal interrupt. The key
   handler lives in rex's input loop, not in the server thread, so a hung server cannot swallow it; `/unshare`
   is the backup.
6. **Idle timeout**: 10 min without a request closes the link (`--idle 5m` to change); an absolute cap of 2 h
   needs a fresh `/share`.
7. **Session log** in rex's own `state/share/<date>-<time>.log` on his machine: time, source IP, method, tool,
   arguments, verdict, size, duration, exit code; **never the token** (a unit test greps for it). Mode 0600 where
   the OS supports it. He can show it to anyone.

## 5. Orchestrator side

- **Claude Code**: one line (**M**) `claude mcp add --transport http colleague http://192.168.1.23:49731/mcp
  --header "Authorization: Bearer <token>"`; tools appear as `mcp__colleague__rex_bash` etc. The owner's own Claude
  Code permissions apply *in addition* to the colleague's (two keys). roni can wrap this as `roni connect <ip>
  <token>` (writes a session-scoped, uncommitted MCP config, removed by `roni disconnect`; roni's part, not rex's).
- **rex / roni on rex as client**: `--mcp "colleague=http://IP:PORT/mcp"` plus the header via an `mcpServers` JSON
  file (V: both exist).
- The orchestrator is told to use `rex_plan` / `rex_say` so the colleague sees the plan; this goes in the roni skill
  text, not in rex.

## 6. Size, stages, tests

| Stage | Content | Done when | Estimate (lines) |
|---|---|---|---|
| 1. Server core | `ai_runtime_rex/core/share/`: `server.py` (http.server, JSON-RPC, session, token, allow-list, limits), `pairing.py` | `initialize`, `tools/list`, `tools/call` of `rex_read_file` work from a real Claude Code against 127.0.0.1; wrong/replayed token refused | ~450 + ~300 test |
| 2. Tools + control | adapters over the existing gate/guard, `rex_say`/`rex_plan`, watch lines, Ctrl+X, timeouts, session log, `/share` `/unshare` in `rex rt`, `rex serve --mcp` | all of section 4; kill switch cancels a running `sleep` | ~400 + ~300 test |
| 3. TLS (optional) | `--tls` via the `openssl` binary, fingerprint line | Claude Code connects with `NODE_EXTRA_CA_CERTS` | ~120 + ~80 test |
| 4. roni wrapper + docs | `roni connect/disconnect`, runbook, AI-REX.md / PROTOCOLS.md / user-guide section | two-machine runbook green | ~150 + docs |

Total about 1100 production + 700 test lines. If stage 4 of the tools plan (`mcp_serve`) is built first, our stage 1
shrinks by ~150 lines; if not, stage 1 builds the shared JSON-RPC handler and the tools plan reuses it.

**Test plan.** (a) Unit: token compare, one-time use, allow-list, 3 strikes, log holds no secret, limits, JSON-RPC
errors, idle clock (fake time). (b) Two processes on one machine over 127.0.0.1 (`--loopback`): a test client (rex's
own `HttpTransport`, V) pairs, lists, calls; permission prompt answered by a scripted terminal; Ctrl+X simulated
through the key-handler hook; kill during a long `bash`. (c) A real Claude Code against 127.0.0.1 (settles the
**M** items: transport flag, headers, `Mcp-Session-Id`, `notifications/cancelled`). (d) Two machines on one LAN
(Windows rex, Linux/Mac orchestrator) as a runbook in `docs/testing/` run by an agent plus the owner watching the
screen. (e) Guard on: `rex_write_file` lands in the copy and shows in the diff.

## 7. Risks

- Plain HTTP on a LAN (section 3); mitigated by allow-list, short timeouts, visible stream; TLS in stage 3.
- A colleague answering "yes" to everything = remote code execution by the owner's model. Mitigation: no "always"
  for remote calls, `bash` text shown in full, guard banner. It is his decision and his log.
- Claude Code's remote-MCP behaviour differs from memory (headers, session id, cancel): test (c) comes first.
- Windows may show a firewall prompt when a process listens on a LAN address; allowing it can need admin (**M**),
  which would break "no admin". Check in stage 1; fallback is the reverse direction (the colleague's rex connects
  out to a listener on the owner's laptop), a larger change.
- Corporate networks may isolate clients (VLAN, Wi-Fi client isolation) or block high ports.
- Raw-key handling for Ctrl+X differs per terminal (Windows Terminal, IntelliJ); `/unshare` is the backup.
- Prompt injection from files the orchestrator reads on the colleague's machine: the gate and the watch stream are
  the only controls; nothing more is promised.

## 8. Status

| item | designed | built | reviewed | deployed |
|---|---|---|---|---|
| Stage 1 server core | 2026-12-02 | - | - | - |
| Stage 2 tools + control | 2026-12-02 | - | - | - |
| Stage 3 TLS (optional) | 2026-12-02 | - | - | - |
| Stage 4 roni wrapper + docs | 2026-12-02 | - | - | - |

## 9. Open questions for the owner (scope / priority only)

1. Is a first version without TLS (LAN + allow-list) acceptable, or is TLS a gate for the first colleague test?
2. Priority: the stage 4 `rex tool serve` (stdio, `kb`) or this cluster server first (they share the handler)?
3. If Windows asks for a firewall exception (admin), is the reverse direction in scope for the first test?
4. Does roni (A1 work) get this feature, or only the personal rex line?

Sources: this repo at 2026-12-02 (`core/mcp/__init__.py`, `core/acp/server.py`, `docs/PROTOCOLS.md`,
`docs/AI-REX.md`, the 2026-11-30 and 2026-12-01 design docs). Claude Code MCP behaviour is from memory, not verified.
