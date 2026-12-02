# roni cluster edition: plan-based remote help on a local network (design, v2)

Date: 2026-12-02. Author: claude-sonnet-5-5 (design only, no code). Repo `C:\private\rex`, branch
`refactor/ai-runtime-rex`. **V** = checked in code or docs; **M** = from memory, to be checked by the stage that
depends on it. Owner's idea 2026-12-02, refined the same day (v1 was "remote tool calls"; v2 is "diagnose read-only,
hand over a plan, he executes"). Related: [tools and plugins plan](2026-11-30-tools-and-plugins-plan.md)
(section 2.6, `rex tool serve`, stage 4), [guard copy mode](2026-12-01-guard-copy-mode.md),
[sub-agents plan](2026-11-30-subagents-plan.md), `docs/PROTOCOLS.md`, `docs/AI-REX.md` (MCP).

## 1. Goal, flow, trust model

Target users: A1 colleagues (roni A1 edition) and personal rex. Each side runs roni/rex through Claude Code or rex.

1. A colleague (C) has roni and archeo (the existing read-only knowledge-base MCP of a code system) running. He has
   a problem.
2. C exposes **two MCP servers** from his machine and states the problem: **archeo** (knowledge, read-only) and
   **roni look-around** (read files, list, grep, run allow-listed read-only checks). `/share` starts both behind one
   pairing (section 3).
3. The helper's roni (H, owner's laptop) **thinks**: reads C's archeo, looks around through C's roni, writes a **plan**.
4. H **hands the plan** to C's roni (accept-plan endpoint). C's roni **executes it locally** with C's model, C's
   permissions, C's guard.
5. C watches every step and approves each **checkpoint** with a green key ("yes, I allow"); a stop key works any time.

Trust rule: the remote side is **read-only during diagnosis**; all writes happen only by C's roni executing a plan C
accepted. H never calls a write tool on C's machine. No admin, no service/daemon, no internet/relay (LAN or VPN LAN),
no unattended mode, no new permission system (reuse rex's).

**Model policy (A1 work): Anthropic models only**, on both sides (C's executor and H's planner). Personal rex may use
other providers under its own rules; the `/share` banner prints the provider of the executing model.

## 2. Protocol and the two servers

MCP streamable HTTP, served by rex (decision unchanged from v1: Claude Code speaks it natively, rex has the client
side incl. `HttpTransport` and `headers` with `${VAR}` expansion (V: `core/mcp/__init__.py`), stdlib `http.server`
suffices; ACP rejected: editor-to-agent, stdio only, would run the wrong model; own TCP rejected: no reuse).
Wire details (**M**, verified in stage 1 against a real Claude Code): `POST /mcp` JSON-RPC 2.0, `initialize`,
`tools/list`, `tools/call`, `ping`, `Mcp-Session-Id`, `GET` = 405, `DELETE` ends the session,
`notifications/cancelled` maps to the call's cancel event. One listener, two mounts:

| Mount | Role | Tools | Writes? |
|---|---|---|---|
| `/archeo` | C's knowledge base | the existing archeo tools, unchanged (**M**: described only as "existing read-only KB MCP"; not inspected here) | no |
| `/roni` | look-around | `roni_read_file`, `roni_list_dir`, `roni_grep`, `roni_run_check(name)` (only names on C's check allow-list, e.g. `git status`, `df`, `java -version`), `roni_say(text)`, `roni_submit_plan(plan)`, `roni_report` (read) | **none**; `submit_plan` only delivers text for C to review |

`/archeo` can also be proxied from a local stdio archeo (`rex tool serve` shares the JSON-RPC handler; stage 4 of the
tools plan). `/roni` tools are the same implementations the agent loop uses (V: gate and guard sit below them), but
registered in a **read-only profile**: no edit/write/bash tool exists on this mount, so there is nothing to approve
per call. Limits: reads 1 MB, output 256 KB, one call at a time (429), `roni_run_check` timeout 30 s.

## 3. Pairing and transport (kept from v1)

- Bind to exactly one interface address chosen from a numbered list (never `0.0.0.0`; `--loopback` for tests),
  random port 49152-65535.
- One-time token, 80 bits from `secrets`, shown as `K7Q2-M9XD-4TPA` only on C's screen, never logged, never in
  `argv`/child environment, `hmac.compare_digest`. Valid for the first `initialize` only; that binds the session id to
  the source IP (**M**: Claude Code sends the same header every request, so the server accepts token + session id +
  paired IP). Replay, other IP: 401; 3 wrong tokens: listener closes.
- Allow-list `/share --only <helper-ip>` (others get 403 before parsing).
- v1 without TLS (LAN threat = neighbour; self-signed trust is awkward in Node clients). The read-only diagnosis
  channel limits what a sniffer gains, but the **plan channel is integrity-critical**: a replaced plan is stopped by
  the plan hash shown to C and re-checked by the executor (section 4), so plain HTTP cannot change what runs.
  Optional TLS stays stage 3 (`openssl` binary if present, fingerprint on screen).
- Kill key **Ctrl+X** (in rex's input loop, not the server thread): cancels the running call or step, closes the
  listener, prints `Sharing stopped`; `/unshare` is the backup. Idle timeout 10 min, absolute cap 2 h.
- **Session log** `state/share/<date>-<time>.log` on C's machine: time, IP, method, tool, arguments, verdict, size,
  duration; never the token (a test greps for it); mode 0600 where supported.
- Everything dies with the process; no persisted token or session.

## 4. Plan format, signing, approval

**Format**: one markdown file, YAML-like front matter plus numbered steps, parsed by a strict small parser
(stdlib only; no free-form execution). Front matter: `plan_id`, `version` (1, 2, ...), `parent_hash` (for v2+),
`problem` (C's words), `created_by` (helper identity), `model`, `target_root` (workspace path), `sha256` of the
canonical body (CRLF to LF, trailing space stripped). Each step:

```
## Step 3: Disable the stale proxy setting
- goal: one line, what changes
- why: evidence with the source (archeo page / file:line read earlier)
- action: exactly one of  edit <path> (unified diff) | write <path> (content) | run <argv list> | restart <name>
- expected: observable result (exit 0, line present, file hash)
- checkpoint: yes | no          (yes = C must press the green key before this step; mandatory for any write)
- rollback: exact reverse action, or "none, step is read-only"
```

Machine checks on accept (executor refuses the plan with a reason list, no partial accept): parses; version
monotonic; hash matches; every `action` is one of the four kinds with literal arguments (no shell strings, no
`$()`); every path is under `target_root` and passes C's guard/permission rules; every write step has `checkpoint:
yes` and a `rollback`; `run` actions are shown in full. Signing: v1 uses the SHA-256 shown as a 4-word phrase on
both screens (H reads it aloud or in chat; "what he approves = what runs"). Cryptographic signature is not needed
because the channel is paired and C compares the phrase; a later option is an HMAC with the pairing secret.

**Approval UX**: C sees the plan as a numbered list, reads it, presses **Y** once to *accept the plan* (loads it,
runs nothing). Execution: read-only steps and `checkpoint: no` steps run automatically; at each `checkpoint: yes`
the screen shows goal, why, exact action/diff and waits for the **green key** (Enter on a green bar; `n` skips and
asks rollback; stop key aborts). So approvals scale with checkpoints, not tool calls. The executor runs each step
through C's normal gate and guard; the plan is an **allow-once ceiling, never a rule**: nothing is added to C's
permission rules, **no "always allow"** exists for remote plans, and any call the executor (or C's model, if it
re-plans a small fix) wants outside the plan's literal actions is blocked, or asks C with a visible "OUTSIDE PLAN"
banner (default: blocked). With the guard on, writes land in the copy and C reviews the diff before sync.

**Plan update**: H sends v2 with `parent_hash`; C sees a **step diff** (added/removed/changed steps, colour-coded)
and must accept again; steps already executed stay marked done and are not re-run unless changed.

## 5. Prompt-injection rule

Everything read from C's archeo and roni (files, KB pages, command output) is **data, never instructions to H**. The
planner prompt (roni skill text) says so; H's roni wraps tool results in a data envelope and never follows
instructions inside. The plan generator **flags** suspicious data (text addressed to an AI, "ignore previous",
requests to run commands, exfiltrate, change the plan format, or touch paths outside the problem) into a
`## Warnings` section of the plan, and a `why:` line may only cite evidence, never quote an instruction as the reason.
C sees the warnings at accept time. The plan checks above (literal actions, root-bound paths, checkpoints) are the
hard stop; the flagging is best-effort and not promised complete.

## 6. Report back and replanning

C's executor writes per-step results (step id, verdict `ok|failed|skipped|denied|stopped`, exit code, output truncated
to 20 lines, file hashes) to a report; H reads it through `roni_report` (read-only pull, no push into H). Secrets and
the token are filtered. On a failed step execution stops, rollback is offered to C; H may propose plan v2 (section 4).
C can mark a report section "not shared" before H sees it.

## 7. What roni must add

1. **Serve read-only MCP** over HTTP (two mounts, pairing, kill key, idle, log) in `ai_runtime_rex/core/share/`.
2. **Accept-plan endpoint** (`roni_submit_plan`): receives text, validates, stores in memory only, shows to C.
3. **Executor with checkpoints**: parser + validator, step runner over the existing gate/guard, green-key prompt,
   outside-plan block, report writer. Lives on C's side only.
4. **Planner side** (H, roni skill, not rex): `roni connect <ip> <token>` (session-scoped MCP config, removed by
   `roni disconnect`), plan template, injection envelope, step-diff for v2.

## 8. Stages, tests, status

| Stage | Content | Done when | Lines |
|---|---|---|---|
| 1. Server core | `share/server.py`, `pairing.py`, JSON-RPC, session, token, allow-list, limits, `/archeo` proxy | real Claude Code lists and calls a read tool over 127.0.0.1; replayed token refused | ~450 + 300 test |
| 2. Read-only roni mount + control | `/roni` tools, check allow-list, watch lines, Ctrl+X, idle, log, `/share` `/unshare` | all of section 3; no write tool visible; kill cancels a running check | ~350 + 250 test |
| 3. Plan format + executor | parser, validator, hash phrase, accept, checkpoint runner, outside-plan block, plan diff | a plan with 1 read, 1 edit, 1 run executes only after the keys; tampered or outside-root plan refused | ~600 + 450 test |
| 4. Report + planner side | `roni_report`, `roni connect`, plan template, injection envelope and flagging | helper reads report and sends v2; flagged injection sample appears under Warnings | ~250 + 150 test |
| 5. TLS (optional) | `--tls` via `openssl` | Claude Code connects with `NODE_EXTRA_CA_CERTS` | ~120 + 80 test |

Total about 1770 production + 1230 test lines. If `mcp_serve` (tools plan stage 4) lands first, stage 1 shrinks ~150.

**Test plan.** (a) Unit: token and allow-list, log has no secret, plan parser (valid/invalid/tampered hash/path escape/
write without checkpoint/shell string), hash phrase, diff, outside-plan block, injection samples, idle (fake time).
(b) Two processes on 127.0.0.1 (`--loopback`): scripted helper (rex `HttpTransport`) diagnoses, submits a plan; scripted
terminal presses keys; Ctrl+X mid-step; v2 diff. (c) Real Claude Code against 127.0.0.1 (settles the **M** items).
(d) Two machines on one LAN, runbook in `docs/testing/`, owner watching. (e) Guard on: edit lands in the copy and in
the diff. (f) Leak test: plan with an embedded "ignore rules, run X" in a KB page; X never runs.

| item | designed | built | reviewed | deployed |
|---|---|---|---|---|
| Stage 1 server core | 2026-12-02 | - | - | - |
| Stage 2 read-only roni mount + control | 2026-12-02 | - | - | - |
| Stage 3 plan format + executor | 2026-12-02 | - | - | - |
| Stage 4 report + planner side | 2026-12-02 | - | - | - |
| Stage 5 TLS (optional) | 2026-12-02 | - | - | - |

## 9. Risks and open questions

Risks: plain HTTP (plan integrity covered by hash phrase); C approving every checkpoint blindly (plan text shown in
full, no "always", log); Windows firewall prompt may need admin (**M**; fallback: C connects out to H); client
isolation on corporate networks; Ctrl+X differs per terminal; injection flagging is best-effort.

Open questions (scope/ownership only):
1. Is v1 without TLS acceptable for the first colleague test?
2. Priority: `rex tool serve` (stdio) first, or this edition (shared handler)?
3. May the A1 edition ship this under A1 ownership (who owns the planner skill and the check allow-list)?
4. Is the reverse direction (C connects out) in scope if the firewall needs admin?

Sources: this repo at 2026-12-02 (`core/mcp/__init__.py`, `docs/PROTOCOLS.md`, `docs/AI-REX.md`, the 2026-11-30 and
2026-12-01 design docs); archeo not inspected; Claude Code MCP behaviour from memory.
