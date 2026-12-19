# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""The core slash commands of the ai-rex REPL (moved out of ``runtime/__main__.py``, cleanup plan step 10).

Each command is a small function ``_cmd_NAME(config, args) -> exit code``; :func:`register_core_commands` puts
them in a :class:`CommandRegistry`. ``/chat`` runs the agent loop kept in :mod:`runtime.repl_state`.
"""

from __future__ import annotations

import functools
import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from ai_runtime_rex.core import Config
from ai_runtime_rex.core.agent import compact_report, switch_model
from ai_runtime_rex.core.permissions import skip
from ai_runtime_rex.core.cli import CommandRegistry, print_shell_result, run_shell, shell_command

from runtime import repl_state
from runtime.repl_helpers import _fmt_tokens, _on_context
from runtime.setup import CONTEXT_ENV, KEY_BASE_URL, KEY_LOCAL_TOOLS, KEY_MODEL, KEY_SHELL_TIMEOUT, KEY_TIMEOUT

CONTINUE_NOTE = "the conversation is kept, type to continue"
EMPTY_TURN_NOTE = ("the model ended the turn without an answer (no text after the tool steps); "
                   f"{CONTINUE_NOTE}, e.g. 'continue'")
_ON = ("1", "true", "on", "yes")


def step_error_message(exc: BaseException, config: Any) -> str:
    """One line for a failed model step; a timeout says how to raise the limit."""
    from kikolib.http import HttpTimeout
    text = str(exc) or exc.__class__.__name__
    if isinstance(exc, (HttpTimeout, TimeoutError)) or "timed out" in text.lower():
        seconds = config.get(KEY_TIMEOUT) or 600
        return (f"model step timed out after {float(seconds):g} s (use /timeout N, or start with --timeout N / "
                f"AI_REX_TIMEOUT); {CONTINUE_NOTE}")
    return f"{text} ({CONTINUE_NOTE})"


def current_allow_buffer(config: Config) -> Any:
    """The allow buffer of the running REPL loop, else the workspace's buffer from the config (or None)."""
    loop = repl_state._REPL_LOOP
    rules: Any = getattr(getattr(loop, "gate", None), "rules", None)
    if getattr(rules, "buffer", None) is not None:
        return rules.buffer
    raw = config.get("permissions.allow_buffer_size")
    if raw is None:
        return None
    from ai_runtime_rex.core.permissions.allow_buffer import get_buffer, parse_size
    return get_buffer(str(Path.cwd()), parse_size(raw))


def print_allow_buffer(config: Config) -> int:  # NOSONAR S3516 - exit-code protocol
    """``--allow-buffer-list``: print the workspace's allow buffer and exit."""
    from ai_runtime_rex.core.permissions.allow_buffer import format_entries
    buf = current_allow_buffer(config)
    if buf is None:
        print("allow buffer: not configured (set --allow-buffer N or AI_REX_ALLOW_BUFFER)")
        return 0
    for warning in buf.warnings:
        print(warning, file=sys.stderr)
    for line in format_entries(buf):
        print(line)
    return 0


def run_allow_command(config: Config, text: str) -> int:
    """``/allow list | remove <path> | clear | size [N]`` with the raw argument text (Windows paths keep their
    backslashes)."""
    from ai_runtime_rex.core.permissions.allow_buffer import allow_command
    code, lines = allow_command(current_allow_buffer(config), text,
                                set_size=lambda n: config.set("permissions.allow_buffer_size", n))
    for line in lines:
        print(line)
    return code


def _llm_factory(config: Config) -> Any:
    """None for the OpenAI-compatible default (the loop builds its own client), else the provider adapter."""
    from ai_runtime_rex.runtime.providers import make_llm
    return lambda: make_llm(config)


def mcp_status_lines(config: Config, loop: Any) -> list[str]:
    """Lines for ``/mcp``: configured servers, and per connected server its tools (before the first message the
    servers are not started yet)."""
    servers = config.get("mcp.servers", {})
    names = [n for n, r in servers.items() if not (isinstance(r, dict) and r.get("enabled") is False)] \
        if isinstance(servers, dict) else []
    if not names:
        return ["No MCP servers configured (use --mcp-config PATH, --mcp NAME=COMMAND or AI_REX_MCP_CONFIG)."]
    tools = getattr(loop, "tools", None)
    if loop is None or getattr(loop, "_mcp_manager", None) is None or tools is None:
        return [f"MCP servers configured: {', '.join(names)} (they start with the first message)"]
    lines = []
    for name in names:
        mine = [t for t in tools.values() if getattr(t, "server", None) == name]
        if getattr(loop._mcp_manager, "get_client", lambda n: None)(name) is None:
            lines.append(f"{name}: not connected (failed to start, see the message at startup)")
            continue
        lines.append(f"{name}: connected, {len(mine)} tool(s)")
        for t in mine:
            mark = " [read-only]" if getattr(t, "read_only", False) else ""
            lines.append(f"  {t.name}{mark} - {str(t.description).splitlines()[0][:80] if t.description else ''}")
    return lines


def shell_banner(config: Config) -> str:
    """One line: which shell runs the bash tool and ! commands."""
    from ai_runtime_rex.core.tools.bash import config_shell, shell_choice
    choice = shell_choice(config)
    shell = config_shell(config)
    if shell is None:
        return f"shell: {choice} - not found"
    family = {"sh": "POSIX sh", "bash": "bash", "zsh": "zsh", "ksh": "Korn shell", "fish": "fish, not POSIX",
              "csh": "C shell, not POSIX", "powershell": "PowerShell", "cmd": "cmd"}.get(shell.kind, shell.kind)
    if config.get("tools.shell_path"):
        source = " [recorded at install]"
    elif choice == "auto":
        source = ""
    else:
        source = f"  [--shell {choice}]"
    return f"shell: {shell.label} ({shell.path}; {family} syntax)" + source


# --- the commands ---------------------------------------------------------------------------------------------

def _cmd_timeout(config: Config, args: dict[str, Any]) -> int:
    value = args.get("_0") or args.get("seconds")
    current = config.get(KEY_TIMEOUT) or 600
    if not value:
        print(f"timeout: {float(current):g} s")
        return 0
    try:
        seconds = float(value)
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError
    except (TypeError, ValueError):
        print("Usage: /timeout N   (seconds, > 0)")
        return 1
    config.set(KEY_TIMEOUT, seconds)
    loop = repl_state._REPL_LOOP
    if loop is not None:
        # A new client picks the value up; the conversation stays.
        from ai_runtime_rex.core.llm import LiteLLMClient
        loop.llm = _llm_factory(config)() or LiteLLMClient.from_config(config)
    print(f"timeout: {seconds:g} s")
    return 0


def _cmd_allow(config: Config, args: dict[str, Any]) -> int:
    text = " ".join(str(args[k]) for k in sorted(k for k in args if k.startswith("_")))
    return run_allow_command(config, text)


def _cmd_help(registry: CommandRegistry, args: dict[str, Any]) -> int:  # NOSONAR S3516 - registry protocol
    if args:
        cmd = args.get("_0", "") or args.get("command", "")
        if cmd in registry._help:
            print(f"/{cmd} — {registry._help[cmd]}")
        else:
            print(f"Unknown command: /{cmd}")
        return 0

    print("Available commands:")
    for name in registry.list_commands():
        print(f"  /{name:<20} — {registry._help[name]}")
    return 0


def _cmd_config(config: Config, args: dict[str, Any]) -> int:
    if not args:
        print("Current configuration:")
        print(json.dumps(config.to_safe_dict(), indent=2, ensure_ascii=False))
        return 0
    verb = args.get("_0")
    if verb == "show" or "show" in args:
        return _config_show(config, args.get("_1") if verb == "show" else args["show"])
    if verb == "set":
        return _config_set(config, args)
    print("Usage: /config [show KEY | set KEY=VALUE]")
    return 1


def _config_show(config: Config, key: Any) -> int:
    from ai_runtime_rex.core.config.config import mask_value
    if not key:
        print("Usage: /config show KEY")
        return 1
    value = mask_value(key, config.get(key))
    print(f"{key} = {json.dumps(value, ensure_ascii=False)}")
    return 0


def _config_set(config: Config, args: dict[str, Any]) -> int:
    """/config set KEY=VALUE [KEY=VALUE ...]; values are already parsed (numbers, true/false, JSON-ish)."""
    from ai_runtime_rex.core.config.config import mask_value
    pairs = {k: v for k, v in args.items() if not k.startswith("_")}
    if not pairs:
        print("Usage: /config set KEY=VALUE")
        return 1
    for key, value in pairs.items():
        config.set(key, value)
        print(f"Set {key} = {json.dumps(mask_value(key, value), ensure_ascii=False)} (this session only)")
    return 0


def _cmd_models(config: Config, args: dict[str, Any]) -> int:
    from ai_runtime_rex.core.llm import LiteLLMClient
    client = LiteLLMClient.from_config(config)
    try:
        models = client.list_models()
    except Exception as e:
        print(f"Error: {e}")
        return 1
    if not models:
        print("No models available")
        return 0
    current = config.get(KEY_MODEL, "")
    for m in models:
        mid = m.get("id", "")
        mark = "*" if mid == current else " "
        print(f"{mark} {mid}")
    return 0


def _cmd_model(config: Config, args: dict[str, Any]) -> int:  # NOSONAR S3516 - registry protocol
    name = args.get("_0", "") or args.get("name", "")
    if not name:
        print(config.get(KEY_MODEL, "(not set)"))
        return 0
    loop = repl_state._REPL_LOOP
    # The one model switch (config, client, new window, ``model_changed`` event).
    status = switch_model(loop, config, name)["context"] if loop is not None else config.set(KEY_MODEL, name)
    print(f"Model: {name}")
    if status:
        print(f"Context {status['percent']}% of {_fmt_tokens(status['limit'])} ({status['source']})")
    return 0


def _cmd_compact(config: Config, args: dict[str, Any]) -> int:  # NOSONAR S3516 - registry protocol
    print(compact_report(repl_state._REPL_LOOP))
    return 0


def _cmd_clear(config: Config, args: dict[str, Any]) -> int:
    if sys.stdout.isatty():
        print("\033[2J\033[H", end="")
    return 0


def _toggle(config: Config, key: str, args: dict[str, Any]) -> bool:
    """Flip the boolean ``key``, or set it from the first argument (1/true/on/yes = on); returns the new value."""
    new = not bool(config.get(key, False))
    if "_0" in args:
        new = str(args["_0"]).lower() in _ON
    config.set(key, new)
    return new


def _cmd_verbose(config: Config, args: dict[str, Any]) -> int:
    new = _toggle(config, "cli.verbose", args)
    print(f"verbose: {'on' if new else 'off'}")
    return 0


def _cmd_local(config: Config, args: dict[str, Any]) -> int:
    if _toggle(config, KEY_LOCAL_TOOLS, args):
        print("WARNING: local tools ON. Tools run on host without Docker guard.")
    else:
        print("local tools: off (Docker guard)")
    return 0


def _cmd_reset(config: Config, args: dict[str, Any]) -> int:
    # Keep the loop: dropping it would leak its MCP server processes.
    if repl_state._REPL_LOOP is not None:
        repl_state._REPL_LOOP.reset_context()
    print("Context cleared.")
    return 0


def _cmd_context(config: Config, args: dict[str, Any]) -> int:  # NOSONAR S3516 - registry protocol
    loop = repl_state._REPL_LOOP
    if loop is None:
        print("No active context.")
        return 0
    usage = loop.context_usage()
    pct = usage["used"] * 100 // max(1, usage["window"])
    print(
        f"messages: {usage['messages']}  tokens: ~{usage['used']} (overhead ~{usage['overhead']})  "
        f"window: {usage['window']}  auto-compact at: {usage['threshold']} ({pct}% used)  "
        f"turn: {usage['turn']}  model: {config.get(KEY_MODEL)}  "
        f"timeout: {float(config.get(KEY_TIMEOUT) or 600):g} s"
    )
    print(shell_banner(config))
    return 0


def _cmd_mcp(config: Config, args: dict[str, Any]) -> int:
    for line in mcp_status_lines(config, repl_state._REPL_LOOP):
        print(line)
    return 0


def _cmd_shell(config: Config, args: dict[str, Any]) -> int:
    command = args.get("command", "") or " ".join(
        str(v) for k, v in sorted(args.items()) if k.startswith("_")
    )
    if not command:
        print("Usage: /shell <command> or ! <command>")
        return 1
    result = run_shell(shell_command("!" + command), timeout=config.get(KEY_SHELL_TIMEOUT, 120), config=config)
    return print_shell_result(result)


def _cmd_doctor(config: Config, args: dict[str, Any]) -> int:
    print("🏥 Doctor Check")
    print("─" * 40)
    print(f"✓ Config: {config.get(KEY_BASE_URL, 'not set')}")
    print(skip.status_line(config) or "✓ Permissions: asked as configured")
    from ai_runtime_rex.core.llm import LiteLLMClient
    try:
        client = LiteLLMClient.from_config(config)
        models = client.list_models()
        print(f"✓ LiteLLM: {len(models)} models available")
    except Exception as e:
        print(f"✗ LiteLLM: {e}")
    try:
        result = subprocess.run(["docker", "version"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
        print("✓ Docker: available" if result.returncode == 0 else "✗ Docker: not running")
    except Exception:
        print("✗ Docker: not installed")
    kiko_db = Path.home() / ".kiko" / "kiko.db"
    print(f"✓ kiko.db: {kiko_db}" if kiko_db.exists() else f"✗ kiko.db: not found ({kiko_db})")
    from ai_runtime_rex.cli import launch
    print("modes:", *launch.mode_lines(launch.look()), sep="\n")
    return 0


class _ChatView:
    """How one /chat turn is shown: JSON (events and tokens collected) or the terminal renderer."""

    def __init__(self, config: Config) -> None:
        from ai_runtime_rex.core.cli.render import Renderer
        self.as_json = bool(config.get("cli.json", False))
        self.no_stream = bool(config.get("cli.no_stream", False))
        self.events: list[dict[str, Any]] = []
        self.tokens: list[str] = []
        self.renderer: Any = None if self.as_json else Renderer(verbose=bool(config.get("cli.verbose", False)))
        if self.as_json:
            self.on_token: Callable[[str], Any] = self._collect_token
        else:
            self.on_token = self.tokens.append if self.no_stream else getattr(self.renderer, "on_token")

    def _collect_token(self, tok: str) -> None:
        if tok:
            self.tokens.append(tok)

    def on_tool_start(self, name: str, a: dict) -> None:
        if self.as_json:
            self.events.append({"type": "tool_start", "name": name,
                                "args": {k: v for k, v in a.items() if not k.startswith("_")}})
        else:
            self.renderer.on_tool_start(name, a)

    def on_tool_end(self, result: Any) -> None:
        if self.as_json:
            self.events.append({"type": "tool_end", "ok": bool(getattr(result, "success", False)),
                                "error": getattr(result, "error", None)})
        else:
            self.renderer.on_tool_end(result)

    def failed(self, error: str, text: Callable[[], str]) -> None:
        if self.as_json:
            print(json.dumps({"ok": False, "error": error, "events": self.events}, ensure_ascii=False))
        else:
            self.renderer.error(text())

    def done(self, response: Any, config: Config) -> None:
        if self.as_json:
            out = {"ok": True, "model": config.get(KEY_MODEL), "response": response or "".join(self.tokens),
                   "events": self.events}
            if repl_state._LAST_CONTEXT:
                out["context"] = dict(repl_state._LAST_CONTEXT)
            print(json.dumps(out, ensure_ascii=False))
            return
        if self.no_stream:
            # renderer wasn't used for tokens; print collected/final
            from ai_runtime_rex.core.cli.render import terminal_safe
            text = response or "".join(self.tokens)
            if text:
                print(terminal_safe(text))
        else:
            self.renderer.final(response)
        if not (response or "").strip():
            self.renderer.warn(EMPTY_TURN_NOTE)  # never a silent stop


def _chat_loop(config: Config, view: _ChatView) -> Any:
    """The REPL's agent loop (created on first use), wired to this turn's view."""
    from ai_runtime_rex.core.agent import create_agent_loop
    if repl_state._REPL_LOOP is None:
        repl_state._REPL_LOOP = create_agent_loop(
            config,
            llm_client=_llm_factory(config)(),  # None = OpenAI-compatible; else the anthropic/gemini adapter
            on_token=view.on_token,
            on_tool_start=view.on_tool_start,
            on_tool_end=view.on_tool_end,
            asker=repl_state._ASKER,
        )
        for loaded in getattr(repl_state._REPL_LOOP, "instruction_paths", None) or []:
            print(f"instructions: {loaded}", file=sys.stderr)
    loop = repl_state._REPL_LOOP
    loop.on_token = view.on_token
    loop.on_tool_start = view.on_tool_start
    loop.on_tool_end = view.on_tool_end
    how = repl_state._CONTEXT_WHERE.get("how")
    if how:
        loop.context_how = f"{how}, or set the environment variable {CONTEXT_ENV}=<tokens>"
    quiet = view.as_json or bool(config.get("cli.quiet", False))
    loop.on_context = lambda status: _on_context(status, quiet=quiet)
    return loop


def _cmd_chat(config: Config, args: dict[str, Any]) -> int:
    prompt = args.get("prompt", "") or args.get("_0", "")
    if not prompt:
        print("Usage: /chat <prompt> or /chat prompt=...")
        return 1
    view = _ChatView(config)
    loop = _chat_loop(config, view)
    repl_state._LAST_CONTEXT.clear()
    try:
        response = loop.run(prompt)
    except KeyboardInterrupt:
        view.failed("interrupted", lambda: "interrupted")
        return 130
    except Exception as e:
        view.failed(str(e), lambda: step_error_message(e, config))
        return 1
    view.done(response, config)
    return 0


def _cmd_exit(config: Config, args: dict[str, Any]) -> int:
    print("Bye.")
    sys.exit(0)


def _cmd_skills(config: Config, args: dict[str, Any]) -> int:
    from ai_runtime_rex.core.skills.cli import run_skills
    return run_skills([str(args[k]) for k in sorted(args) if k.startswith("_")], config)


def _cmd_session(config: Config, args: dict[str, Any]) -> int:
    print("Sessions: not implemented yet")
    return 0


# name, help text, handler(config, args)
_COMMANDS: tuple[tuple[str, str, Callable[[Config, dict[str, Any]], int]], ...] = (
    ("timeout", "Show or set the HTTP timeout per model step in seconds (/timeout 600)", _cmd_timeout),
    ("allow", "Allow buffer: /allow list | remove <path> | clear | size [N]", _cmd_allow),
    ("config", "Show or change the configuration", _cmd_config),
    ("models", "List the models of the gateway", _cmd_models),
    ("model", "Show or change the active model", _cmd_model),
    ("clear", "Clear the screen", _cmd_clear),
    ("verbose", "Toggle verbose output", _cmd_verbose),
    ("local", "Toggle local tools (on the host, without the Docker guard)", _cmd_local),
    ("reset", "New session/context (clears the current conversation)", _cmd_reset),
    ("compact", "Compact the conversation now (the start rules are restored)", _cmd_compact),
    ("context", "Show the size of the current context", _cmd_context),
    ("mcp", "List the MCP servers and their tools", _cmd_mcp),
    ("shell", "Run a local shell command (same as ! <command>)", _cmd_shell),
    ("doctor", "Check the system state", _cmd_doctor),
    ("chat", "Send a message to the agent", _cmd_chat),
    ("skills", "Manage skills", _cmd_skills),
    ("session", "Manage sessions", _cmd_session),
)


def register_core_commands(registry: CommandRegistry, config: Config) -> None:
    """Register core slash commands."""
    registry.register("help", "Show help for commands")(functools.partial(_cmd_help, registry))
    for name, help_text, handler in _COMMANDS:
        registry.register(name, help_text)(functools.partial(handler, config))
    registry.register("exit", "Exit ai-rex", aliases=["quit", "q"])(functools.partial(_cmd_exit, config))
