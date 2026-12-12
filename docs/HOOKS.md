# Command hooks: payload schema

Command hooks (`hooks.pre_tool`, `hooks.post_tool` in the config) are external commands (argument list, no shell)
that receive one JSON object on stdin and run with the workspace as their working directory. Implementation:
`ai_runtime_rex/core/hooks/commands.py` (payload), `ai_runtime_rex/core/agent/gate.py` (the gate calls it).

## Payload

```json
{
  "event": "pre_tool",
  "tool": "fileops",
  "args": {"operation": "read", "path": "a.txt"},
  "cwd": "C:/work/project",
  "session": null,
  "mode": "guard",
  "host": "rex",
  "agent_id": "reviewer-ab12cd34",
  "role": "REVIEWER",
  "session_id": "20261212-101500-ab12"
}
```

| Field | Meaning |
|---|---|
| `event` | `pre_tool` or `post_tool` |
| `tool` | tool name (`bash`, `fileops`, `edit`, ...) |
| `args` | the model's arguments; internal keys `_role` / `_agent_id` are removed |
| `cwd` | workspace the hook runs in (null if unknown) |
| `session` | older field, only set when the runner was built with a session name; kept unchanged |
| `mode` | `guard`, `local` or `sandbox` |
| `host` | constant `"rex"`: tells a shared guard which runtime is calling |
| `agent_id` | id of the sub-agent making the call; `null` for the top-level session |
| `role` | role name of that sub-agent (for example `REVIEWER`); `null` for the top-level session or when unknown |
| `session_id` | id of the session the call belongs to (null when the call is made outside an agent loop) |

`post_tool` payloads add `ok` (bool), `error` (string or null) and `result_preview` (at most 2000 characters).

Where the values come from: the agent loop (`LoopOptions.agent_id`, `role`, `depth`). A loop with `depth > 0` is a
sub-agent and reports its id and role; the top-level loop (`depth == 0`) reports `null` for both, because its default
id and role are placeholders. `session_id` is the loop's session manager id. A call made outside an agent loop
(for example `rex rt`) sends `null` for `agent_id` and `role`.

## Compatibility

The new fields (`host`, `agent_id`, `role`, `session_id`) are additions; every older field keeps its name and value,
so a hook written before them keeps working (tests: `tests/test_hook_caller_ctx.py`).

## Pre-tool answer

- exit 0, empty stdout: no opinion
- exit 0, stdout `{"decision": "allow|deny|ask", "reason": "..."}`
- exit 2: deny, stderr is the reason
- any other exit, timeout, spawn failure or bad output: `hooks.on_error` (`deny` by default, or `ignore`)

The strictest answer wins (deny, then ask, then allow). A hook can never allow `bash` without a question.

## Sandbox auto bash

Normally a hook `allow` never allows `bash` without a question: rex always asks for bash. One opt-in exception:
when ALL three hold, a `pre_tool` hook answer `allow` for `bash` is final (no question):

1. the config key `permissions.sandbox_auto_bash` is the boolean `true`;
2. rex itself detects a sandbox: a Linux container (`/.dockerenv` or `/run/.containerenv` exists) or WSL
   (`/proc/sys/kernel/osrelease` contains `microsoft` or `wsl`). Environment variables are never consulted, and on
   Windows and macOS hosts detection is always false;
3. a `pre_tool` hook is configured and answered `allow`.

If any condition fails, nothing changes: rex asks. A hook `deny` (or a deny rule) always wins. The decision source
is `hook+sandbox` in this case (`hook` otherwise). When the key is set, rex prints one line at start, for example
`sandbox auto bash: on (container marker /.dockerenv)` or `sandbox auto bash: off (no container marker and not WSL)`.

```yaml
permissions:
  sandbox_auto_bash: true
hooks:
  pre_tool:
    - match: "bash"
      command: ["python", "/opt/guard/check.py"]
```

The detection is one function, `detect_sandbox()` in `ai_runtime_rex/core/agent/gate.py` (tests: `tests/test_sandbox_auto_bash.py`).
