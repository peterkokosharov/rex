# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-sonnet-5-6
# Licensed under MIT License

"""User-configured hook commands (pre_tool / post_tool and the host events).

A hook is an external command (argument list, never a shell) that receives one
JSON object on stdin and runs with the workspace as its working directory.

Pre-tool contract:
  * exit 0, empty stdout      -> no opinion
  * exit 0, stdout JSON       -> {"decision": "allow|deny|ask", "reason": "..."}
  * exit 2                    -> deny, stderr is the reason
  * any other exit / timeout / spawn failure / malformed output
                              -> ``on_error`` (``deny`` by default, or ``ignore``)

Post-tool: stdout text (at most 2 KB) is returned as a note. A post hook can
never undo the call; failures are reported in the note, never raised.

Host events (session_start, prompt, pre_compaction, post_compaction, model_changed, stop; docs/HOOKS.md) use the
same entries and the same stdin JSON, but only observe: the answer is ignored and a failure is logged.
Payload: see docs/HOOKS.md. Besides event/tool/args/cwd/session/mode every payload names the caller: ``host``
("rex"), ``agent_id`` (None = the top-level session), ``role`` (None when unknown) and ``session_id``.

Config shape (see docs/plans/2026-11-23-rex-gaps.md)::

    hooks:
      pre_tool:  [{match: "bash|edit", command: ["python", "check.py"], timeout: 10}]
      post_tool: [{match: "edit", command: ["ruff", "format"], timeout: 20}]
      model_changed: [{command: ["python", "audit.py"]}]
      on_error: deny
"""

from __future__ import annotations

import fnmatch
import json
import logging
import os
import subprocess
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

from rexlib import proc as procutil
from rexlib.proc import drop_skip_env

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 10.0
EVENT_TIMEOUT = 3.0  # observe-only events run synchronously, one process each: keep them short
HOST = "rex"  # payload field ``host``: lets a shared guard tell rex from other runtimes
# Observe-only host events a config may list under ``hooks`` (``pre_tool`` / ``post_tool`` have their own lists).
EVENT_NAMES = ("session_start", "prompt", "pre_compaction", "post_compaction", "model_changed", "stop")
MAX_NOTE_CHARS = 2048
MAX_REASON_CHARS = 2048
ON_ERROR_VALUES = ("deny", "ignore")
DECISIONS = ("allow", "deny", "ask")
# Strictness order for combining several pre hooks: deny > ask > allow.
_RANK = {"deny": 3, "ask": 2, "allow": 1}


@dataclass(frozen=True)
class HookCommand:
    """One configured hook command."""

    match: str
    command: tuple[str, ...]
    timeout: float = DEFAULT_TIMEOUT

    def matches(self, tool: str) -> bool:
        """Match a tool name against ``a|b`` alternatives, each an fnmatch glob.

        An empty match or ``*`` matches every tool. Matching is case-sensitive.
        """
        pattern = (self.match or "*").strip() or "*"
        return any(
            fnmatch.fnmatchcase(tool, part.strip())
            for part in pattern.split("|")
            if part.strip()
        )


@dataclass
class PreHookResult:
    """Combined outcome of all matching pre-tool hooks.

    ``decision`` is ``None`` (no opinion), ``allow``, ``deny`` or ``ask``.
    ``error`` is True when the decision came from a failed hook handled by
    ``on_error`` (so callers can tell a crash from a deliberate deny).
    """

    decision: Optional[str] = None
    reason: str = ""
    error: bool = False

    @property
    def denied(self) -> bool:
        return self.decision == "deny"


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "..."


def _decode(data: Optional[bytes]) -> str:
    return (data or b"").decode("utf-8", errors="replace")


def parse_hooks(raw: Any, default_timeout: float = DEFAULT_TIMEOUT) -> list[HookCommand]:
    """Parse a config list into HookCommand objects.

    Entries that are not mappings or have no usable command list are skipped.
    """
    hooks: list[HookCommand] = []
    if not isinstance(raw, (list, tuple)):
        return hooks
    for entry in raw:
        if not isinstance(entry, Mapping):
            continue
        command = entry.get("command")
        if not isinstance(command, (list, tuple)) or not command:
            continue
        if not all(isinstance(c, str) for c in command) or not command[0]:
            continue
        try:
            timeout = float(entry.get("timeout", default_timeout))
        except (TypeError, ValueError):
            timeout = default_timeout
        if timeout <= 0:
            timeout = default_timeout
        match = entry.get("match", "*")
        hooks.append(HookCommand(
            match=match if isinstance(match, str) else "*",
            command=tuple(command),
            timeout=timeout,
        ))
    return hooks


def _list_problem(section: Mapping[str, Any], name: str) -> str:
    """What is wrong with the hook list ``hooks.<name>`` ("" = nothing)."""
    raw = section.get(name)
    if raw is None:
        return ""
    if not isinstance(raw, (list, tuple)):
        return f"hooks.{name} is not a list"
    for number, entry in enumerate(raw, 1):
        if not parse_hooks([entry]):
            return f"hooks.{name} entry {number} has no usable command list"
    return ""


def pre_hook_problem(hooks_config: Any) -> str:
    """Why the pre_tool guard of this ``hooks`` section cannot be trusted ("" = it can). A guard that is written wrong
    must fail closed: ``parse_hooks`` alone would drop it and every call would be allowed."""
    if hooks_config is None:
        return ""
    if not isinstance(hooks_config, Mapping):
        return f"the hooks section is {hooks_config!r:.60} and not a mapping"
    allowed = ("pre_tool", "post_tool", "on_error", *EVENT_NAMES)
    unknown = sorted(str(k) for k in hooks_config if k not in allowed)
    if unknown:
        return f"unknown key under hooks: {', '.join(unknown)} (allowed: {', '.join(allowed)})"
    return _list_problem(hooks_config, "pre_tool")


@dataclass
class _Outcome:
    returncode: Optional[int]
    stdout: str
    stderr: str
    failure: str = ""  # non-empty: spawn failure or timeout


class CommandHookRunner:
    """Runs configured pre_tool / post_tool hook commands."""

    def __init__(
        self,
        pre_tool: Sequence[HookCommand] = (),
        post_tool: Sequence[HookCommand] = (),
        on_error: str = "deny",
        cwd: Optional[str] = None,
        session: Optional[str] = None,
        mode: Optional[str] = None,
        events: Optional[Mapping[str, Sequence[HookCommand]]] = None,
    ) -> None:
        self.pre_tool = list(pre_tool)
        self.post_tool = list(post_tool)
        self.events = {k: list(v) for k, v in (events or {}).items() if k in EVENT_NAMES and v}
        # who is calling (agent_id, role, session_id): set by the loop that owns this runner, added to every payload
        self.caller: dict[str, Any] = {}
        self.on_error = on_error if on_error in ON_ERROR_VALUES else "deny"
        self.broken = ""  # why the configured pre_tool guard is unusable: every call is then denied
        self.post_problem = ""  # why a post_tool entry was dropped: reported, never blocking
        self.config_files: Sequence[Any] = ()  # where the hooks section can be repaired (set by the gate)
        self.cwd = cwd
        self.session = session
        self.mode = mode
        self.auto_allowed = False
        self.pre_env: Optional[Mapping[str, str]] = None  # the whole environment of pre_tool hook processes when set (auto bash: fixed, minimal)
        self.pre_cwd: Optional[str] = None  # cwd of pre_tool hook processes when set (outside the workspace); payload cwd stays

    @classmethod
    def from_config(
        cls,
        hooks_config: Optional[Mapping[str, Any]],
        cwd: Optional[str] = None,
        session: Optional[str] = None,
        mode: Optional[str] = None,
    ) -> "CommandHookRunner":
        """Build from the ``hooks`` section of the user config (may be None)."""
        cfg: Mapping[str, Any] = hooks_config if isinstance(hooks_config, Mapping) else {}
        on_error = cfg.get("on_error", "deny")
        runner = cls(
            pre_tool=parse_hooks(cfg.get("pre_tool")),
            post_tool=parse_hooks(cfg.get("post_tool")),
            on_error=on_error if isinstance(on_error, str) else "deny",
            cwd=cwd,
            session=session,
            mode=mode,
            events={name: parse_hooks(cfg.get(name), EVENT_TIMEOUT) for name in EVENT_NAMES},
        )
        runner.broken = pre_hook_problem(hooks_config)
        runner.post_problem = _list_problem(cfg, "post_tool")
        if runner.post_problem:
            log.warning("hook config: %s; it does not run", runner.post_problem)
        return runner

    @property
    def has_hooks(self) -> bool:
        return bool(self.pre_tool or self.post_tool or self.events or self.broken or self.post_problem)

    def run_event(self, event: str, payload: Mapping[str, Any]) -> None:
        """Send ``payload`` to every hook command of a host event. Observe only: the answer is ignored, a failure
        is logged, nothing is raised."""
        for hook in self.events.get(event, ()):
            try:
                out = self._execute(hook, payload)
            except Exception as exc:  # a hook must never break the loop
                log.warning("hook %s failed on %s: %s", hook.command[0], event, exc)
                continue
            if out.failure or out.returncode:
                log.warning("hook %s on %s: %s", hook.command[0], event,
                            out.failure or f"exit {out.returncode}: {_clip(out.stderr, 200)}")

    # -- public API ---------------------------------------------------------

    def run_pre(self, tool: str, args: Optional[Mapping[str, Any]] = None,
                caller: Optional[Mapping[str, Any]] = None) -> PreHookResult:
        """Run all matching pre hooks; the strictest decision wins (deny > ask > allow)."""
        if self.broken:
            where = ", ".join(str(f) for f in self.config_files) or "your config file"
            return PreHookResult("deny", f"pre_tool hook config is invalid: {self.broken}. Repair the hooks section in "
                                         f"{where} or the AI_REX_HOOKS__* variables", True)
        best = PreHookResult()
        payload = self._payload("pre_tool", tool, args, caller)
        for hook in self.pre_tool:
            if not hook.matches(tool):
                continue
            result = self._run_one_pre(hook, payload)
            if result.decision is None:
                continue
            if _RANK[result.decision] > _RANK.get(best.decision or "", 0):
                best = result
            if best.decision == "deny":
                break  # nothing can be stricter; skip remaining hooks
        return best

    def run_post(
        self,
        tool: str,
        args: Optional[Mapping[str, Any]] = None,
        ok: bool = True,
        error: Optional[str] = None,
        result_preview: str = "",
        caller: Optional[Mapping[str, Any]] = None,
    ) -> str:
        """Run all matching post hooks; returns the joined stdout notes (<= 2 KB)."""
        payload = self._payload("post_tool", tool, args, caller)
        payload["ok"] = bool(ok)
        payload["error"] = error
        payload["result_preview"] = result_preview
        notes: list[str] = [f"[hook config: {self.post_problem}]"] if self.post_problem else []
        for hook in self.post_tool:
            if not hook.matches(tool):
                continue
            out = self._execute(hook, payload)
            if out.failure:
                notes.append(f"[hook {hook.command[0]}: {out.failure}]")
            elif out.stdout.strip():
                notes.append(out.stdout.strip())
        return _clip("\n".join(notes), MAX_NOTE_CHARS)

    # -- internals ----------------------------------------------------------

    def _payload(self, event: str, tool: str, args: Optional[Mapping[str, Any]],
                 caller: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
        payload = self._base_payload(event, tool, args, caller)
        if event == "pre_tool":
            payload["auto_allowed"] = self.auto_allowed  # --dangerously-skip-permissions answers the ask itself
        return payload

    def _base_payload(self, event: str, tool: str, args: Optional[Mapping[str, Any]],
                      caller: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
        """The JSON sent to a hook. ``caller`` (agent_id, role, session_id) overrides ``self.caller``; missing = None."""
        caller = {**self.caller, **(caller or {})}
        return {
            "event": event,
            "tool": tool,
            "args": dict(args or {}),
            "cwd": self.cwd,
            "session": self.session,
            "mode": self.mode,
            "host": HOST,
            "agent_id": caller.get("agent_id"),
            "role": caller.get("role"),
            "session_id": caller.get("session_id") or self.session,
        }

    def _execute(self, hook: HookCommand, payload: Mapping[str, Any], cwd: Optional[str] = None,
                 env: Optional[Mapping[str, str]] = None) -> _Outcome:
        argv = list(hook.command)
        # A bare command name is resolved through PATH ourselves (Windows launchers such as
        # npx.cmd work; the workspace and the current directory are never searched). Never
        # fall back to the bare name: that would let the OS search the current directory.
        if not os.path.dirname(argv[0]) and not (os.altsep and os.altsep in argv[0]):
            resolved = procutil.safe_which(argv[0], exclude=(self.cwd,) if self.cwd else ())
            if resolved is None:
                return _Outcome(None, "", "", f"not found on PATH: {argv[0]}")
            argv[0] = resolved
        try:
            data = json.dumps(payload, default=str).encode("utf-8")
        except (TypeError, ValueError) as exc:  # pragma: no cover - default=str covers it
            return _Outcome(None, "", "", f"cannot encode payload: {exc}")
        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=cwd or self.cwd or None,
                env=dict(env) if env is not None else drop_skip_env(os.environ),
                shell=False,
                **procutil.popen_group_kwargs(),
            )
        except (OSError, ValueError) as exc:
            return _Outcome(None, "", "", f"cannot run: {exc}")
        try:
            stdout, stderr = proc.communicate(data, timeout=hook.timeout)
        except subprocess.TimeoutExpired:
            procutil.kill_tree(proc)
            try:
                proc.communicate(timeout=5)
            except (subprocess.TimeoutExpired, OSError, ValueError):
                pass
            return _Outcome(None, "", "", f"timed out after {hook.timeout:g}s")
        except (OSError, ValueError) as exc:
            procutil.kill_tree(proc)
            return _Outcome(None, "", "", f"cannot run: {exc}")
        return _Outcome(proc.returncode, _decode(stdout), _decode(stderr))

    def _on_error(self, hook: HookCommand, why: str) -> PreHookResult:
        if self.on_error == "ignore":
            return PreHookResult()
        return PreHookResult("deny", _clip(f"pre_tool hook {hook.command[0]} failed: {why}", MAX_REASON_CHARS), True)

    def _run_one_pre(self, hook: HookCommand, payload: Mapping[str, Any]) -> PreHookResult:
        out = self._execute(hook, payload, self.pre_cwd, self.pre_env)
        if out.failure:
            return self._on_error(hook, out.failure)
        if out.returncode == 2:
            reason = _clip(out.stderr, MAX_REASON_CHARS) or f"denied by hook {hook.command[0]}"
            return PreHookResult("deny", reason)
        if out.returncode != 0:
            detail = _clip(out.stderr, 200)
            why = f"exit {out.returncode}" + (f": {detail}" if detail else "")
            return self._on_error(hook, why)
        text = out.stdout.strip()
        if not text:
            return PreHookResult()
        try:
            obj = json.loads(text)
        except ValueError:
            return self._on_error(hook, "stdout is not valid JSON")
        if not isinstance(obj, dict):
            return self._on_error(hook, "stdout JSON is not an object")
        decision = obj.get("decision")
        if "decision" not in obj and set(obj) - {"reason"}:  # a misspelt key is not "no opinion"
            return self._on_error(hook, "stdout JSON has no \"decision\" key")
        if decision is None:
            return PreHookResult()
        if decision not in DECISIONS:
            return self._on_error(hook, f"unknown decision {decision!r}")
        given = obj.get("reason")
        return PreHookResult(decision, _clip(given, MAX_REASON_CHARS) if isinstance(given, str) else "")
