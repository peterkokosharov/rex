# rex: sub-agents (the `task` tool) - implementation plan

Date: 2026-11-30. Author: claude-opus-5-5 (plan only, no code). Repo read: `C:\private\rex`, branch
`refactor/ai-runtime-rex`, read-only (another agent was editing it). **V** = checked in the code at the place
given; **A** = assumed, to be checked in the step that depends on it.

Builds on `docs/DESIGN-orchestration.md` revision 3 (sub-agents are OS processes, `<role>.md` per role,
`spawn(role)` is the only primitive, D1-D4) and its Fable review. This plan replaces that design's task part
(sections 4, steps 3-4c, thread model) with process-based steps on top of **rexlib**. Approval modes (its section 5,
steps 1-2) and the protocol-2 tasks panel (sections 6-7) stay as written there and are not repeated here.

## 0. Where we start (checked)

- `ai_runtime_rex/extras/orchestrator/taskspawn.py` (V): `task` tool that honestly returns `not_implemented`;
  registered only by the old asyncio `Orchestrator` (`orchestrator.py`, 534 lines, in the shrink-only allow list).
  `RolePolicy` in `extras/orchestrator/policy.py` (V) already holds model, max_steps, allowed_tools, sandbox, rules.
- `rexlib.loop.run(provider, messages, tools, hooks, options)` (V, `rexlib/rexlib/loop/`) already has every budget
  a sub-agent needs: `Limits(max_turns, max_input_tokens, cost_cap_usd, run_timeout, tool_timeout, ...)`,
  `ToolPolicy(enabled, decide, ask)`, `LoopHooks(around_tool, on_usage, ...)`, `RunResult(status, usage, cost_usd,
  tool_decisions, ...)`. `rexlib.testing.FakeProvider` (V) gives scripted models.
- `rex rt` = `rexlib.cli.workflow` + rex tools + `PermissionRules` in local mode (`ai_runtime_rex/rt/parts.py`, V).
  `CliOptions` has no hook for extra slash commands and tools are built before the `Gateway` exists (V).
- `PermissionRules.evaluate(tool, args, mode) -> RuleVerdict` (V, `core/permissions/rules.py:380`): deny > ask >
  allow > buffer > mode default; `PermissionGate.check` adds hooks and the asker (V, `core/agent/gate.py:211`).
- `procutil.kill_tree` + own process group (V); bash env scrub `is_secret_env` (V, `core/tools/bash.py`);
  `skills.parse_frontmatter` returns a flat `dict[str, str]` (V), so lists in frontmatter are comma-separated.
- Hook events `SUBAGENT_SPAWN` / `SUBAGENT_COMPLETE` exist (V, `core/hooks/__init__.py:38-39`).

## 1. Model: what a sub-agent is

A sub-agent is **one child OS process running one `rexlib.loop.run`** with its own fresh messages, a role, a
narrowed tool policy and a budget. It has a **name** (unique per parent session, e.g. `scout-1`, or given by the
caller) and a **run id** (`r-<yyyymmdd-hhmmss>-<4 hex>`).

**Role file** `<name>.md`: frontmatter + Markdown body (the body is the role's system prompt). Search order:
`<workspace>/.ai-rex/roles/` (only in a trusted workspace, like `AGENTS.md`), then `~/.config/ai-rex/roles/`,
then built-ins shipped in `ai_runtime_rex/extras/subagents/roles/`. First hit wins (no merging).

```
---
name: scout
description: Finds files and facts; never writes.
model: small                      # gateway class or model id; must be in subagents.models
tools: fileops, git, grep         # names only, no globs; intersected with the parent's tools
access: read                      # read | write
spawn:                            # roles this one may start; empty = none
max_turns: 15
max_tokens: 200000                # input tokens over the whole run
max_cost_usd: 0.20
max_seconds: 300
deny: bash(*), fileops(write:**)  # extra rules, same syntax as permissions.deny; only deny/ask allowed
ask:
context: minimal                  # minimal | project (adds the workspace AGENTS.md)
---
You are a scout. Find ... Report with the `finish` tool.
```

Data shapes (`ai_runtime_rex/extras/subagents/spec.py`, frozen dataclasses, ~120 lines):

```python
@dataclass(frozen=True)
class Budget:            # every field None = take the parent's remaining share
    max_turns: int | None; max_tokens: int | None; max_cost_usd: float | None; max_seconds: float | None
@dataclass(frozen=True)
class Role:
    name: str; description: str; body: str; model: str; tools: tuple[str, ...]; access: str
    spawn: tuple[str, ...]; budget: Budget; deny: tuple[str, ...]; ask: tuple[str, ...]; context: str; source: str
@dataclass(frozen=True)
class Brief:
    task: str; done_when: str; files: tuple[str, ...] = (); notes: str = ""
@dataclass(frozen=True)
class ChildSpec:         # everything the child gets; sent as the first JSONL line on stdin, never in argv
    name: str; run_id: str; role: Role; brief: Brief; depth: int; tool_mode: str
    tools: tuple[str, ...]; rules: dict; budget: Budget; workspace: str; resume_messages: tuple[dict, ...] = ()
```

`roles.py` (~150 lines): `load_role(name, workspace, trusted) -> Role`, `list_roles(...)`, `RoleError` (file
and key, never content). Unknown keys, a `tools` entry with `*`/`?`, `allow` rules, `access` other than
read/write: refused at load.

**Model per role:** `model` names a gateway class (`small`, `large`) or a model id. Allowed set =
`subagents.models` in the config (default: every class of the gateway file). Unknown -> error result, no spawn.

**Depth:** `subagents.max_depth` default **1** (D4: children never get `task`). If the owner raises it (hard cap 2),
a child gets the `task` tool only when `depth < max_depth` **and** its role lists `spawn`; it can start only those
roles. Depth is set by the parent in the spec; the child cannot change it.

**Budget:** the effective budget = field-wise minimum of (role, call override, parent's remaining). Cost and tokens
are counted **by the parent** (it makes the model calls, section 2), so the gateway's daily class caps hold for
children automatically and a child's cost lands in the same ledger.

## 2. Security: never more rights than the parent

1. **Model calls go through the parent.** The child has no provider, no gateway file and no keys. Its provider is
   `ChannelProvider` (implements rexlib's `Provider.complete`) that sends `model_request` over stdout and waits for
   `model_reply`. The parent runs `gateway.complete(target, request)`, charges the child, and refuses with a
   `cost_cap` error once the child's budget is used. This makes "secrets never passed" structural.
2. **Environment:** the child starts with an allowlist env (`PATH`, `SYSTEMROOT`, `WINDIR`, `COMSPEC`, `HOME`,
   `USERPROFILE`, `TEMP`, `TMP`, `LANG`, `LC_ALL`, `TERM`, the shell settings) minus anything `is_secret_env`
   flags; nothing from `rex.config` / gateway file. Test: parent sets `FAKE_API_KEY`, child's `os.environ` lacks it.
3. **Tools:** child tools = `role.tools` ∩ the parent's **resolved** tool names (no globs reach the child), minus
   `task*` unless depth allows, minus every `mcp__*` (no MCP in children, as D4/M4). `access: read` removes
   write-only tools and adds deny rules for every non-read kind (deny, not ask: a read agent never blocks).
4. **Rules are narrowed, never widened** (`narrow.py`, ~120 lines):
   `narrow_rules(parent: dict, role: Role) -> dict` returns the parent's `allow/ask/deny/defaults` plus the role's
   `deny`/`ask` appended; role `allow` is refused at load. `decide_narrowed(parent_rules, child_rules, mode)`
   evaluates **both** and returns the stricter (DENY > ASK > ALLOW). Session-only "allow always" answers of the
   parent are copied in as allow rules (they are the parent's rights); the persistent allow store is read-only for
   the child (`persist=False`). Property test: for a table of ~60 calls, the child's decision is never less strict
   than the parent's.
5. **Tool mode only gets stricter:** guard > sandbox > local. Child mode = stricter of (parent's mode, role's
   minimum). A child of a guard parent can never run tools on the host.
6. **ASK from a child:** the child sends `ask{id, tool, kind, summary, detail, args}`. The parent first re-checks
   the call against its **own** rules (a deny there = deny, no question), then shows it to the human through the
   app's asker, main line = the gate summary, label `[scout-1 / scout]` second (Fable minor 8). Answers: once /
   always **for this child run** (kept in the child's memory only, never written to the parent's store) / deny.
   Non-interactive parent (one-shot, pipe, ACP today, `DenyAsker`) or a background child: auto-deny with reason
   `no human to ask`; the child sees a refused tool result. Ctrl+C while a question is open = deny + cancel.
7. **Docker guard:** in guard mode each child gets its **own** guard container from the same image (the guard
   client is one sequential server per container, Fable M5), with the same `.git` read-only mounts
   (`git_protect_mounts`, V; REMOVED 2026-12-01 with mount mode: a sub-agent in the guard works on a copy volume, and `SandboxManager.get_container_mounts` is refused) and the parent's network setting or stricter. A `read` role mounts the workspace
   `:ro`, so the read-only promise holds even if a rule is wrong. Container start time is the price (A: ~1 s).
8. **Results are data:** the parent model gets the child result as a tool result (capped 16 KB) wrapped in a
   header the content cannot fake (as rex tool results already do); child text never enters a user-role message.

## 3. Context: what goes in, what comes back

**In (fresh, minimal):** system = short sub-agent preamble ("You are a sub-agent ... you cannot talk to the user;
end with the `finish` tool") + role body + workspace/OS line (+ workspace `AGENTS.md`, trust-gated, 16 KB cap, only
with `context: project`). One user message rendered from the `Brief`: task, done-when, file list, notes. Nothing
from the parent's history, profiles, memory or skills. A `capsule.json` per run records the hashes of the system
prompt and tool schemas, model, budget and depth (idea 8), so "why did the reviewer not see X" can be answered.

**Out:** the child must call `finish` (a tool only children have; its arguments are the result). The **host**
fills the facts the model could invent:

```python
@dataclass(frozen=True)
class AgentResult:
    name: str; run_id: str; role: str; model: str
    status: str        # done | blocked | failed | cancelled | budget | no_finish
    summary: str       # from finish, <= 2 KB
    findings: tuple[dict, ...]        # {severity, file, line, text} from finish, <= 50
    question: str      # set when status == blocked (the child needs an answer to go on)
    files_changed: tuple[str, ...]    # from the host's own record of executed writes, not from the model
    commands_run: tuple[str, ...]     # same, executed bash/git commands
    turns: int; tokens_in: int; tokens_out: int; cost_usd: float; seconds: float; log_dir: str
```

`status` comes from `RunResult.status` + the cancel flag + whether `finish` was called, never from the text (Fable
M2). A plain-text last answer without `finish` gives `no_finish` with the text as summary. The child's transcript
is written to its log dir and never sent to the parent model.

## 4. Execution

- **Subprocess, always** (owner decision R1). In-process only in tests: `run_child(spec, channel) -> AgentResult`
  is a plain function; the process entry just wires it to stdin/stdout.
- **Start** (`process.py`, ~180 lines): `child_argv() -> list[str]` in one place (`sys.executable -I` + a small
  bootstrap file that puts the parent's package root on `sys.path`; `-I` so `PYTHON*` env and the workspace cannot
  plant modules). `Popen(..., stdin=PIPE, stdout=PIPE, stderr=<log file>, env=child_env(), cwd=workspace,
  **own_group())`. The spec goes as the first stdin line.
- **Channel** (`channel.py`, ~150 lines): JSON lines, one object per line, `type` + `id`. Parent -> child:
  `start`, `model_reply`, `ask_reply`, `cancel`. Child -> parent: `hello{pid, protocol: 1}`, `model_request`,
  `ask`, `event{kind: tool_start|tool_end|turn, short}`, `result`. Line limit 1 MB; a bad line from the child
  ends it as `failed` (the parent never trusts child output beyond the schema).
- **Manager** (`manager.py`, ~250 lines): `SubagentManager(gateway, ask, log_root, config)` with
  `spawn(role: str, brief: Brief, *, name=None, background=False, budget=None) -> Handle`,
  `wait(names, timeout) -> list[AgentResult]`, `cancel(name_or_star)`, `list() -> list[AgentStatus]`,
  `resume(name, brief) -> Handle`, `close()`. One service thread per running child reads its channel and answers
  model calls and asks; a lock serialises gateway calls (A: `Gateway` thread safety unchecked; the lock removes
  the question).
- **Parallel:** background children only `access: read` (D1), at most `subagents.max_parallel` = 2 (D3; the CLI
  gateway runs 4 CLI calls). At the cap `spawn` returns an error result; no queue.
- **Cancel:** first Ctrl+C -> `cancel` message to the foreground child (it stops at the next check, its open tool
  call is answered, partial result written), 3 s grace, then `terminate`, then `kill_tree`. Second Ctrl+C within
  3 s -> kill all children at once. Children are in their own process group, so the console's Ctrl+C reaches only
  the parent, which decides. Parent exit kills every child (Windows: job object via `procutil`; POSIX: process
  group). Background children survive a stopped answer, not the session.
- **Timeouts:** `max_seconds` twice: the child's `Limits.run_timeout` (clean stop) and a parent watchdog at
  `max_seconds + 10` (kill, status `failed: timeout`). A model call in flight when the child is killed is
  abandoned; the gateway records it (V, docstring).
- **Logs and audit** per run under `<state>/agents/<workspace-hash>/<name>/<run_id>/`: `spec.json` (no secrets),
  `capsule.json`, `events.jsonl` (every decision, who answered an ask, every tool call with exit status and output
  size), `transcript.jsonl`, `stderr.log`, `result.json`. `SUBAGENT_SPAWN`/`SUBAGENT_COMPLETE` hooks fire.
  Retention: the last 50 runs per workspace.
- **Resume by name:** `resume(name, brief)` starts a new process with the stored transcript plus the new brief as
  the next user message. Rights and budget are **recomputed from the parent now**, never restored from disk. Only
  finished runs resume. This is also the "ask the orchestrator" channel: a child that needs a decision ends with
  `status: blocked` + `question`; the parent (model or human) answers by resuming it.

## 5. UX

**rex rt / CLI (first).** Needs two additive rexlib changes (1.x minor): `CliOptions.commands` (extra slash
commands) and `CliOptions.on_session(session)` (lets the app build the `task` tool once the `Gateway` exists).

- While a foreground child runs, one updating status line (no child tokens streamed):
  `  > scout-1 (scout, small)  read src/app.py  . 4 turns . 12.3k tok . $0.01 . 18s`
- Its questions use the normal permission prompt, labelled `[scout-1 / scout]`.
- On end, one line: `  < scout-1 done in 41s, 2 files changed, 3 findings (/agent scout-1)`; on failure the
  log path is printed and kept (Pi's "left open on failure", without opening windows: no focus stealing).
- `/agents` table: name, role, model, state, elapsed, turns, tokens, cost, last action. `/agent NAME` = result
  (summary, findings, files changed); `/agent NAME log` = last 30 events; `/agent stop NAME|*`;
  `/roles` = available roles and where each came from.
- **ai-rex REPL and JSONL front-ends (later):** the same manager; the bridge emits `task_start/update/end` and
  tagged `permission` events exactly as `DESIGN-orchestration.md` section 7 (protocol 2, opt-in by `hello`).
  The TUI panel renders those events (section 6 there); nothing new in this plan.

## 6. Orchestration patterns (recipes, not core)

Recipes are role files + one skill text the top session follows (and a `rex agents run <recipe>` script later if
wanted). The core only offers `spawn/wait/cancel/resume` and the `task` tool.

**Orchestration 1 (planner -> writer -> tests -> reviewer).** Roles `planner` (read, large), `writer` (write,
medium), `tester` (write `tests/**` only, runs the test command), `reviewer` (read,
large, different model from writer). Foreman = the top session: brief planner, give the plan to writer
(foreground), tester, reviewer; at most 2 review rounds by `resume(writer, findings)`; stop on reviewer `done`.

**Orchestration 2 (two teams, read-only reviewer, foreman).** `test-writer` (model A, `deny: fileops(write:src/**),
edit(src/**)`) and `code-writer` (model B, `deny: fileops(write:tests/**), edit(tests/**)`) - the write scopes are
plain deny rules, so narrowing enforces them. Tests first (separate writer), then code; `reviewer` read-only on a
third model; the foreman runs the tests itself and decides. Until worktrees exist the two writers run one after
the other (D1); running them truly in parallel needs per-agent git worktrees (out of scope, question 2).

## 7. Steps (each one small, testable, merged on its own)

All new code in `ai_runtime_rex/extras/subagents/` (no import from `core` into it the other way; the layering test
gets the new package). Every file <= 500 lines, functions <= 60, <= 7 parameters (records instead); stdlib only.

| # | Step | Done when | Tests that prove it |
|---|------|-----------|---------------------|
| 1 | **Roles, spec, narrowing** (pure): `spec.py`, `roles.py`, `narrow.py`; 5 built-in roles (scout, planner, writer, tester, reviewer) | roles load from 3 places in order; bad files refused with file+key; narrowing done | `test_subagent_roles.py` (order, trust gate, bad keys, globs and `allow` refused); `test_subagent_narrow.py` (property table: child never looser; tool intersection; mcp/task removed; depth; budget minimum; mode only stricter) |
| 2 | **Child runner in-process**: `child.py` `run_child(spec, channel)` on `rexlib.loop.run`, `ChannelProvider`, `finish` tool, host record of writes/commands, `AgentResult` | a scripted child finishes, hits each limit, misses `finish`, gets a denied call | `test_subagent_child.py` with `FakeProvider` behind a fake channel: status per `RunStatus`; `files_changed` from the host record even when `finish` lies; transcript never in the result |
| 3 | **Process + channel**: `process.py`, `channel.py`, bootstrap | a real child process runs a scripted model end to end on Windows and Linux | env has no `FAKE_API_KEY`; spec not in argv; bad child line -> `failed`; watchdog kill; `kill_tree` leaves no process (both OS, skip with reason elsewhere) |
| 4 | **Manager + `task` tool, foreground**: `manager.py`, `tool.py` (`task`, `task_result`), asks to the app asker, auto-deny when non-interactive, logs/audit, hooks; old `taskspawn.py` becomes a shim to the new tool | the top agent delegates and gets a structured result; Ctrl+C stops a child within 5 s | asks re-checked against parent deny; "always" stays per child run; cost charged to the gateway ledger; cancel before start (Fable M2); second Ctrl+C kills; log files complete |
| 5 | **rex rt UX**: rexlib `CliOptions.commands` + `on_session` (additive, rexlib tests), status line, `/agents`, `/agent`, `/roles` | `rex rt` shows a delegated run live and the table after | scripted console tests (as `rexlib.cli` tests do): lines, table, stop command, labelled question |
| 6 | **Background, parallel, resume**: read-only background, cap 2, `task_wait`, `task_cancel`, `resume`, `blocked` status | two scouts run in parallel; a blocked child is resumed with the answer | cap error; write role refused in background; resume recomputes rights (parent loses a rule -> child loses it); parent exit kills children |
| 7 | **Guard mode**: per-child container, `:ro` workspace for read roles, network never wider | a guard parent's children run only in containers | docker-marked tests (skip without Docker): write from a read child fails at the mount; no host execution path |
| 8 | **Recipes**: role files + skill texts for orchestration 1 and 2; docs (`docs/AI-REX.md`, README "not done" line, `docs/INDEX.md`) | both recipes run end to end with fake models | one integration test per recipe with scripted models: order of spawns, deny of out-of-scope writes, review round via resume |

After each step: suite green, docs in the same commit, review by a different model before the next step.

**Out of scope:** parallel writers and git worktrees; MCP tools in children; depth > 2; streaming child tokens to
the user; ACP `session/request_permission`; the TUI/Qt/web panels (they follow DESIGN section 7 later);
resuming a run that was killed mid-way; waking an idle parent when a background child ends; deleting the old
asyncio `Orchestrator` (question 5).

## 8. Risks and owner questions

Risks: cost growth with many children (answer: parent-counted budgets, gateway daily caps, depth 1, cap 2);
prompt injection through a child result (data-only tool result, host-filled facts, deny rules still apply);
guard container start time per child (measure in step 7; a read child in local mode stays cheap); Windows process
and Ctrl+C behaviour (both-OS tests in step 3); two engines (ai-rex `AgentLoop` and rexlib) - the child uses
rexlib only, so the old loop gains nothing new.

Questions for the owner (each yes/no or a choice):

1. Child context default: 1) minimal (role + brief only) or 2) also the workspace `AGENTS.md`, as revision 3 R2
   said? (recommended: 1, with `context: project` per role)
2. After step 8, build parallel writers in separate git worktrees (orchestration 2 truly in parallel)? (yes/no;
   recommended: not before the recipes have been used for a while)
3. Keep depth 1 (no sub-sub-agents), or allow depth 2 through the role `spawn` list? (recommended: depth 1)
4. Which surface gets sub-agents first: 1) `rex rt`, 2) the full `ai-rex` REPL + JSONL front-ends? (recommended: 1)
5. Delete the old asyncio `Orchestrator` (`extras/orchestrator/orchestrator.py`) when step 4 lands? (yes/no;
   recommended: yes)

---

Sources: `C:\private\rex` working tree read 2026-11-30 (`README.md`, `AGENTS.md`, `docs/INDEX.md`,
`docs/DESIGN-orchestration.md` rev. 3 of 2026-11-25, `docs/reviews/DESIGN-orchestration-review-fable.md`
2026-11-24, `docs/reviews/2026-11-30-review-opus.md`, `rexlib/rexlib/loop/*`, `rexlib/rexlib/cli/*`,
`rexlib/rexlib/gateway/__init__.py`, `ai_runtime_rex/core/agent/{loop,gate}.py`,
`ai_runtime_rex/core/permissions/rules.py`, `ai_runtime_rex/core/guard/__init__.py`, `ai_runtime_rex/rt/*`,
`ai_runtime_rex/extras/orchestrator/*`); `C:\private\research\ideas-for-rex-2026-11-30.md` (2026-11-30).
