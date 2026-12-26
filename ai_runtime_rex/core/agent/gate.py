# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5, claude-sonnet-5-6
# Licensed under MIT License

"""Permission gate for tool calls in the agent loop.

Order of decisions for one call (strictest first):

1. a deny rule denies, whatever hooks say;
2. a pre_tool hook that denies (or fails with ``on_error: deny``) denies;
3. an ask (from a rule, the mode default, or a hook) goes to the asker;
4. otherwise the call is allowed.

A hook "allow" turns an ask into an allow but never overrides a deny rule. For ``bash`` it never allows without a
question, except in "sandbox auto bash" (``permissions.sandbox_auto_bash: true``, rex itself detects a container or
WSL, a pre_tool hook answered allow): there the hook's allow is final. A deny always wins. See docs/HOOKS.md.
``_role`` / ``_agent_id`` are internal and are stripped before rules, hooks and
askers see the arguments.

Asking is pluggable: any object with ``ask(PermissionRequest) -> str`` works.
The answer is ``allow_once``, ``allow_always``, ``allow_always_folder`` or
``deny`` (anything else is a deny). With an allow buffer attached to the rules
(``permissions.allow_buffer_size`` > 0), "always" for a fileops / edit path
inside the workspace is remembered in the buffer (``allow_always_folder``: its
folder); other calls keep the exact allow-always rules. The default :class:`DenyAsker` denies, which is the right behaviour
for one-shot runs without a UI.
"""

from __future__ import annotations

import dataclasses
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Protocol

from ..hooks.commands import CommandHookRunner
from .sandbox_auto import MINIMAL_ENV, bad_environment, detect_sandbox, hook_files, rex_code_paths, trust_guard
from rex_tools.permissions.actions import PROFILE_BASH_ALLOW, SecurityManager, action_for
from rex_tools.permissions import skip
from rex_tools.permissions.arg_check import arg_problem
from rex_tools.permissions.cmd_overrides import for_workspace
from rex_tools.permissions.hard_deny import shell_kind
from rex_tools.permissions.base import PermissionResult
from rex_tools.permissions.rules import (
    MODE_GUARD,
    MODE_LOCAL,
    MODE_SANDBOX,
    PermissionRules,
    _host,
)
from rex_tools.permissions.rules import buffer_target
from ..tools.base import INTERNAL_ARGS, Tool, default_describe

ALLOW_ONCE = "allow_once"
ALLOW_ALWAYS = "allow_always"
ALLOW_ALWAYS_FOLDER = "allow_always_folder"
DENY = "deny"
MAX_DETAIL_CHARS = 20000
TRUNCATED_MARK = "... (truncated)"   # the one marker for text cut for a display (card, preview, history)


@dataclass
class PermissionRequest:
    """What an asker is shown. ``args`` has the internal keys removed. ``detail`` is cut at MAX_DETAIL_CHARS
    (20 000) characters with a "... (truncated)" line; ``detail_format`` says how to show it: "diff" (a unified
    diff, e.g. the edit tool's preview) or "text"."""

    id: str
    tool: str
    kind: str
    summary: str
    detail: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    rule: Optional[str] = None
    reason: str = ""
    # Allow buffer: what "always" remembers ("read src/app.py"), and the folder offered for
    # "always for the folder" ("" = no folder choice).
    remember: str = ""
    remember_folder: str = ""
    detail_format: str = "text"


def detail_format(detail: str) -> str:
    """'diff' when ``detail`` is a unified diff (file headers and a hunk), else 'text'."""
    return "diff" if detail.startswith("--- ") and "\n+++ " in detail and "\n@@" in detail else "text"


class Asker(Protocol):
    """Interface P4 implements for REPL / JSONL / ACP."""

    def ask(self, request: PermissionRequest) -> str:
        """Return ``allow_once``, ``allow_always`` or ``deny``. May block."""


class DenyAsker:
    """Default asker: denies every question (one-shot, no UI)."""

    def ask(self, request: PermissionRequest) -> str:  # NOSONAR S1172 - asker interface; this one always denies
        return DENY


@dataclass
class GateDecision:
    allowed: bool
    reason: str = ""
    source: str = ""  # rule / hook / user / default / skip
    auto_allowed: bool = False  # an ask answered "allow" by --dangerously-skip-permissions


def strip_internal(args: Mapping[str, Any] | None) -> dict[str, Any]:
    return {k: v for k, v in (args or {}).items() if k not in INTERNAL_ARGS}


def resolve_mode(config: Any) -> str:
    """local when ``cli.unsafe_local_tools`` is set; else sandbox if configured; else guard."""
    if config is not None and config.get("cli.unsafe_local_tools"):
        return MODE_LOCAL
    configured = str(config.get("permissions.mode", "") if config is not None else "").lower()
    return MODE_SANDBOX if configured == MODE_SANDBOX else MODE_GUARD


def emit_notice(notify: Optional[Callable[[str, str], None]], severity: str, text: str) -> None:
    """``notify(severity, text)`` when given (embedded use), else one ``ai-rex: text`` line on stderr."""
    if notify is not None:
        notify(severity, text)
    else:
        print(f"ai-rex: {text}", file=sys.stderr)


def attach_allow_buffer(rules: PermissionRules, config: Any, workspace: str,
                        notify: Optional[Callable[[str, str], None]] = None) -> None:
    """Attach the workspace's allow buffer when ``permissions.allow_buffer_size`` is set (> 0).

    The plain REPL / one-shot set it (default 1024, ``--allow-buffer`` / ``AI_REX_ALLOW_BUFFER``); a config file
    may set it too. ``permissions.allow_buffer_persist`` false keeps the buffer in memory only (the rex web child:
    "Always" lasts for that process and never reaches disk). A bad value or an unusable state folder leaves the buffer off (noted in ``rules.errors``).
    The warnings go to ``notify("warning", text)`` when given (embedded use), else to stderr.
    """
    def warn(text: str) -> None:
        emit_notice(notify, "warning", text)

    raw = config.get("permissions.allow_buffer_size") if config is not None else None
    if raw is None:
        return
    from rex_tools.permissions.allow_buffer import get_buffer, parse_size
    from rex_tools.permissions.memory_buffer import MemoryAllowBuffer
    keep = config.get("permissions.allow_buffer_persist", True)
    try:
        size = parse_size(raw)
        if keep is False or str(keep).strip().lower() in ("0", "false", "no", "off"):
            rules.buffer = MemoryAllowBuffer(workspace, size)  # no file access; its folder stays protected (rex web)
        else:
            rules.buffer = get_buffer(workspace, size)
    except (ValueError, OSError) as exc:
        rules.errors.append(f"allow buffer off: {exc}")
        warn(f"allow buffer off: {exc}")
        return
    for warning in rules.buffer.warnings:  # a corrupt file: said once, on stderr (never on a protocol stdout)
        warn(warning)
    rules.buffer.warnings.clear()


def reject_bash_allow(rules: PermissionRules, notify: Optional[Callable[[str, str], None]] = None) -> list[str]:
    """SM step 14: drop allow rules that name bash (a pattern must never allow the shell); each one is noted in
    ``rules.errors`` and, when ``notify`` is given, as a warning. Returns the rejected rule texts."""
    bad = [r for r in rules.allow if r.tool_matches("bash")]
    rules.allow = [r for r in rules.allow if r not in bad]
    for rule in bad:
        text = (f"allow rule {rule.text!r} ignored: bash always asks (it cannot be allowed by a pattern); "
                "answer the question, or use a role profile")
        rules.errors.append(text)
        if notify is not None:
            notify("warning", text)
    return [r.text for r in bad]


class PermissionGate:
    """Rules + command hooks + asker, evaluated before every tool call."""

    def __init__(
        self,
        rules: PermissionRules,
        hooks: Optional[CommandHookRunner] = None,
        asker: Optional[Asker] = None,
        mode: str = MODE_GUARD,
        config: Any = None,
        id_prefix: str = "",
    ) -> None:
        self.rules = rules
        self.hooks = hooks
        self.asker: Asker = asker or DenyAsker()
        self._mode = mode
        # With a config the mode is live: ``/local on`` in the REPL flips
        # ``cli.unsafe_local_tools`` and the very next check sees local mode.
        self._config = config
        self._counter = 0
        # Request ids are "<prefix>:perm-<n>" when a prefix is set (one gate per agent,
        # e.g. "t-3"), so questions from several agents never share an id.
        self.id_prefix = id_prefix
        for hook in (hooks.pre_tool if hooks is not None else []):  # the guard program and scripts: protected paths
            rules.extra_protected += hook_files(tuple(hook.command), rules.workspace)
        # Sandbox auto bash is decided ONCE here and pinned: a marker file created later cannot switch it on.
        self._auto_bash: tuple[bool, str] = self._pin_auto_bash()

    @property
    def mode(self) -> str:
        """Current mode; resolved from the config on every read when one is attached."""
        if self._config is not None:
            return resolve_mode(self._config)
        return self._mode

    @mode.setter
    def mode(self, value: str) -> None:
        """Pin the mode; detaches the config."""
        self._mode = value
        self._config = None

    @classmethod
    def from_config(
        cls,
        config: Any,
        asker: Optional[Asker] = None,
        workspace: Optional[str] = None,
        session: Optional[str] = None,
        persist: bool = True,
        id_prefix: str = "",
        notify: Optional[Callable[[str, str], None]] = None,
    ) -> "PermissionGate":
        """A gate from the config's ``permissions`` and ``hooks``; ``notify``: see ``attach_allow_buffer``."""
        workspace = workspace or str(Path.cwd())
        mode = resolve_mode(config)
        perms = config.get("permissions", {}) if config is not None else {}
        rules = PermissionRules(perms if isinstance(perms, dict) else {}, workspace, persist=persist)
        attach_allow_buffer(rules, config, workspace, notify)
        hooks_cfg = config.get("hooks", {}) if config is not None else {}
        hooks = CommandHookRunner.from_config(hooks_cfg, cwd=workspace, session=session, mode=mode)
        hooks.config_files = getattr(config, "sources", ())
        gate = cls(rules, hooks if hooks.has_hooks else None, asker, mode, config=config, id_prefix=id_prefix)
        if gate.skip_asks:
            skip.announce()  # also when the setting came from the environment or a file: always loud
        if not gate._profile_bash():
            reject_bash_allow(rules, notify)
        if config is not None and config.get("permissions.sandbox_auto_bash") is not None:
            emit_notice(notify, "info", gate.sandbox_auto_bash_status)
        return gate

    def _pin_auto_bash(self) -> tuple[bool, str]:
        """(active, why) for sandbox auto bash, from the YAML config key, the hooks and the system (docs/HOOKS.md)."""
        try:
            flag = self._config.get("permissions.sandbox_auto_bash", yaml=True) if self._config is not None else None
        except TypeError:  # a config object that cannot say "YAML only" never turns this on
            flag = None
        if flag is not True:
            return False, "permissions.sandbox_auto_bash is not true in the config file"
        hooks = self.hooks
        if hooks is None or not hooks.pre_tool:
            return False, "no pre_tool hook configured"
        if hooks.on_error != "deny":
            return False, "hooks.on_error is not deny (a failing guard must deny)"
        if not any(h.matches("bash") for h in hooks.pre_tool):
            return False, "no pre_tool hook matches bash (use match: \"*\")"
        for key in ("hooks.pre_tool", "hooks.on_error"):  # the environment must not add or change the guard
            if self._config.get(key) != self._config.get(key, yaml=True):
                return False, f"{key} comes from the environment or .env, not from the trusted config file"
        bad = bad_environment()
        if bad:
            return False, f"{bad} is set in rex's environment: it loads code into rex and the guard"
        trusted, why, commands = trust_guard(hooks, getattr(self._config, "sources", ()), extra=rex_code_paths())
        if not trusted:
            return False, why
        active, why = detect_sandbox()
        if active:  # run exactly the resolved absolute paths, from "/" (never the workspace or a temp folder)
            if commands is not None:
                hooks.pre_tool = [dataclasses.replace(h, command=c) for h, c in zip(hooks.pre_tool, commands)]
            hooks.pre_cwd, hooks.pre_env = "/", dict(MINIMAL_ENV)  # no inherited LD_*, PATH or HOME tricks
        return active, why

    def _sandbox_auto_bash(self) -> tuple[bool, str]:
        """The pinned (active, why). A pinned mode (``gate.mode = ...`` detaches the config) turns it off."""
        if self._config is None:
            return False, "mode pinned: config detached"
        return self._auto_bash

    @property
    def sandbox_auto_bash_status(self) -> str:
        """One line for the start log: whether sandbox auto bash is active and why / why not."""
        active, why = self._sandbox_auto_bash()
        return f"sandbox auto bash: {'on' if active else 'off'} ({why})"

    def _plain_bash_ask(self, name: str, clean: dict[str, Any], mode: str) -> bool:
        """True when the only reason to ask is rex's plain "bash always asks" default: no owner ask rule, no
        "cannot be checked" signal (dynamic command word, too complex), no deny. Those keep asking."""
        plain = SecurityManager(self.rules, bash_asks=False).check(action_for(name, clean, self.rules.workspace), mode)
        return plain.source == "default"

    def _shell(self) -> str | None:
        """Kind of the shell that runs bash commands (decides the dialect of the power / session check); cached."""
        if "_shell_kind" not in self.__dict__:
            self._shell_kind = shell_kind(self._config)
        return self._shell_kind

    def _profile_bash(self) -> bool:
        """True for a role profile (``permissions.profile_bash_allow``): its allow rules for bash come from the
        profile file, the only place that may allow bash until typed capability actions replace them (SM step 12)."""
        return self._config is not None and self._config.get("permissions.profile_bash_allow") is PROFILE_BASH_ALLOW

    def set_asker(self, asker: Optional[Asker]) -> None:
        self.asker = asker or DenyAsker()

    @property
    def skip_asks(self) -> bool:
        """``--dangerously-skip-permissions``: every ask becomes an allow, in local mode only (never a deny)."""
        return self.mode == MODE_LOCAL and skip.requested(self._config)

    def _auto_allow(self, name: str, clean: dict[str, Any], tool: Optional[Tool]) -> GateDecision:
        skip.log_auto_allowed(self._config, name, self._describe(name, clean, tool)[0])
        return GateDecision(True, "", "skip", auto_allowed=True)

    # -- before the call
    def check(self, name: str, args: Mapping[str, Any] | None, tool: Optional[Tool] = None,
              caller: Optional[Mapping[str, Any]] = None) -> GateDecision:
        """Decide one call. ``caller`` (agent_id, role, session_id) is passed to the command hooks only.

        Fail closed: malformed arguments and any exception in the checks, the parser or a hook are a deny."""
        try:
            problem = arg_problem(name, args)
            if problem:
                return GateDecision(False, problem, "args")
            return self._check(name, args, tool, caller)
        except Exception as exc:
            return GateDecision(False, f"Permission denied (internal check error: {type(exc).__name__}; "
                                       "refused to be safe)", "error")

    def _check(self, name: str, args: Mapping[str, Any] | None, tool: Optional[Tool],
               caller: Optional[Mapping[str, Any]]) -> GateDecision:
        clean = strip_internal(args)
        mode = self.mode
        manager = SecurityManager(self.rules, bash_asks=not self._profile_bash(), skip=self.skip_asks, shell=self._shell(), lists=True)
        verdict = manager.check(action_for(name, clean, self.rules.workspace), mode)
        if verdict.decision == PermissionResult.DENY:
            return GateDecision(False, verdict.reason or "Permission denied", "rule")

        decision = verdict.decision
        hook_decision = None
        if self.hooks is not None:
            self.hooks.mode = mode
            self.hooks.auto_allowed = self.skip_asks and decision == PermissionResult.ASK and verdict.source != "list"
            pre = self.hooks.run_pre(name, clean, caller=caller)
            hook_decision = pre.decision
            if pre.denied:
                return GateDecision(False, f"Permission denied by hook: {pre.reason}".rstrip(": "), "hook")
            if hook_decision == "ask" and self.skip_asks:  # skip never answers a question the hook wanted asked
                return GateDecision(False, "Permission denied by hook: it asked, and permissions are skipped "
                                           "(--dangerously-skip-permissions)", "hook")
            if hook_decision == "ask":
                decision = PermissionResult.ASK
            elif hook_decision == "allow" and decision == PermissionResult.ASK:
                if name != "bash":
                    return GateDecision(True, "", "hook")
                # bash: a hook may tighten, never allow without a question - except in a detected sandbox
                if self._sandbox_auto_bash()[0] and self._plain_bash_ask(name, clean, mode):
                    return GateDecision(True, "allowed by hook in sandbox", "hook+sandbox")

        if decision != PermissionResult.ASK:
            return GateDecision(True, "", "rule" if verdict.source == "allow" else "default")
        if self.skip_asks and verdict.source != "list":  # a list ask is sticky: skip does not answer it
            return self._auto_allow(name, clean, tool)
        return self._ask(name, clean, verdict, tool, hook_decision)

    def _ask(self, name: str, clean: dict[str, Any], verdict: Any, tool: Optional[Tool],
             hook_decision: Optional[str]) -> GateDecision:  # NOSONAR S1172 - kept for the call shape
        summary, detail = self._describe(name, clean, tool)
        remember, folder = self._buffer_offer(name, clean, verdict.kind)
        self._counter += 1
        request = PermissionRequest(
            id=f"{self.id_prefix}:perm-{self._counter}" if self.id_prefix else f"perm-{self._counter}",
            tool=name,
            kind=verdict.kind,
            summary=summary,
            detail=detail,
            args=clean,
            rule=None if verdict.source == "list" else verdict.rule,
            reason=verdict.reason if verdict.source != "default" else "",
            remember=remember,
            remember_folder=folder,
            detail_format=detail_format(detail),
        )
        try:
            answer = self.asker.ask(request)
        except Exception as exc:  # a broken asker must never allow a call
            return GateDecision(False, f"Permission denied (asker failed: {exc})", "user")
        if answer in (ALLOW_ALWAYS, ALLOW_ALWAYS_FOLDER):  # a list ask: "always" adds the head to the allowed list
            if verdict.source == "list":
                for_workspace(self.rules.workspace).remember(verdict.rule or "")
            else:
                self._remember(name, clean, verdict.kind, folder if answer == ALLOW_ALWAYS_FOLDER else "")
            return GateDecision(True, "", "user")
        if answer == ALLOW_ONCE:
            return GateDecision(True, "", "user")
        return GateDecision(False, "Permission denied by user", "user")

    def _buffer(self) -> Any:
        buf = getattr(self.rules, "buffer", None)
        return buf if buf is not None and getattr(buf, "enabled", False) else None

    def _buffer_offer(self, name: str, clean: dict[str, Any], kind: str) -> tuple[str, str]:
        """(what "always" stores in the buffer, folder offered) for the prompt; ("", "") when not buffered."""
        buf = self._buffer()
        target = buffer_target(name, clean)
        if buf is None or target is None or name == "bash" or kind not in ("read", "write"):
            return "", ""
        resolved = buf.resolve(target)
        if resolved is None:
            return "", ""
        rel = buf.relative(resolved[0])
        parent = os.path.dirname(resolved[0])
        folder = buf.relative(parent) if parent != resolved[0] and buf.inside(parent) and rel != "." else ""
        if folder == "." or (folder and os.path.isdir(resolved[0])):
            folder = ""  # a folder already ("always" covers all below it), or the workspace root: never offered
        return f"{kind} {rel}", folder

    def _remember(self, name: str, clean: dict[str, Any], kind: str, folder: str) -> None:
        """Store an "always" answer: in the allow buffer for paths inside the workspace, else as exact rules."""
        buf = self._buffer()
        target = buffer_target(name, clean)
        if buf is not None and target is not None and name != "bash" and kind in ("read", "write"):
            if buf.add(kind, folder or target) is not None:
                return
        if name != "bash":  # bash always asks: an "always" answer is never stored as a rule (step 14)
            self.rules.add_allow_always(name, clean)
        if buf is not None and name == "bash" and target is not None:
            buf.add("exec", target)  # record where commands were approved (never allows a command)

    @staticmethod
    def _describe(name: str, clean: dict[str, Any], tool: Optional[Tool]) -> tuple[str, str]:
        describe = getattr(tool, "describe", None)
        try:
            summary, detail = describe(dict(clean)) if callable(describe) else default_describe(name, clean)
        except Exception:
            summary, detail = default_describe(name, clean)
        detail = str(detail)
        if len(detail) > MAX_DETAIL_CHARS:
            detail = detail[:MAX_DETAIL_CHARS] + "\n" + TRUNCATED_MARK
        return str(summary), detail

    # -- during the call
    def check_redirect(self, from_url: str, to_url: str) -> Optional[str]:
        """webfetch redirect hook: None to follow, else the refusal reason.

        The target is always evaluated against the rules: deny refuses (also
        on the same host, e.g. a denied URL glob), allow follows, an ask from
        the mode default follows only on the same host, and an explicit ask
        rule always refuses (fetching the new URL directly asks the normal
        way). Hooks and the asker are not consulted mid-call.
        """
        try:
            return self._check_redirect(from_url, to_url)
        except Exception as exc:  # fail closed: a broken check refuses the redirect
            return f"redirect refused (internal check error: {type(exc).__name__})"

    def _check_redirect(self, from_url: str, to_url: str) -> Optional[str]:
        new_host = _host(to_url)
        verdict = self.rules.evaluate("webfetch", {"url": to_url}, self.mode)
        if verdict.decision == PermissionResult.DENY:
            return f"redirect to {new_host or to_url} refused: {verdict.reason}"
        if verdict.decision == PermissionResult.ALLOW:
            return None
        if self.skip_asks:
            return None  # --dangerously-skip-permissions: an ask follows (a deny was refused above)
        if verdict.source == "default" and new_host and new_host == _host(from_url):
            return None  # only the mode default asks: same host, follow
        if verdict.source != "default":
            return (f"redirect to {new_host or to_url} refused: {verdict.reason}; "
                    f"fetch {to_url} directly")
        return (f"redirect to another host ({new_host or to_url}) refused: it needs its own "
                f"permission; fetch {to_url} directly")

    # -- after the call
    def post(self, name: str, args: Mapping[str, Any] | None, ok: bool,
             error: Optional[str] = None, result: Any = None,
             caller: Optional[Mapping[str, Any]] = None) -> str:
        """Run post_tool hooks; returns the note to append to the result (may be empty)."""
        if self.hooks is None:
            return ""
        try:
            preview = result if isinstance(result, str) else json.dumps(result, default=str, ensure_ascii=False)
        except (TypeError, ValueError):
            preview = str(result)
        try:
            self.hooks.mode = self.mode
            return self.hooks.run_post(name, strip_internal(args), ok=ok, error=error,
                                       result_preview=preview[:2000], caller=caller)
        except Exception as exc:  # post hooks never break the call
            return f"[post hook failed: {exc}]"
