#!/usr/bin/env python3
# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""Runtime CLI entry point: ``main()``, the dispatch to the modes and the REPL loop.

The parts live next to it (cleanup plan step 10): ``cli_args`` (argument parser), ``setup`` (config assembly),
``repl_commands`` (slash commands), ``repl_helpers`` (asker, context warnings, launch lines, completion) and
``repl_state`` (the process state). Every name that used to be defined here is still importable from here, and
the state names (``_REPL_LOOP``, ``_ASKER``, ...) read and write :mod:`runtime.repl_state`.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

import ai_runtime_rex.core as core
from ai_runtime_rex.rt.banner import needs_ascii, startup_banner
from rex_tools.permissions import skip
from ai_runtime_rex.core import Config, get_config
from ai_runtime_rex.core.agent.cli_hints import unknown_option_error
from ai_runtime_rex.core.config.paths import migrate_legacy_config, set_quiet
from ai_runtime_rex.core.cli import (
    ArgumentParser,
    CommandRegistry,
    HistoryManager,
    ReadlineInterface,
    is_shell_line,
    print_shell_result,
    run_shell,
    shell_command,
)

from runtime import repl_state
from runtime.cli_args import _FLAG_ARITY, _flag_arity, _legacy_config_arg, _only_flags, create_parser
from runtime.repl_commands import (
    CONTINUE_NOTE,
    EMPTY_TURN_NOTE,
    _llm_factory,
    current_allow_buffer,
    mcp_status_lines,
    print_allow_buffer,
    register_core_commands,
    run_allow_command,
    shell_banner,
    step_error_message,
)
from runtime.repl_helpers import (
    _INVISIBLE,
    _LAUNCH_NAMES,
    LAUNCH_HINT,
    TerminalAsker,
    _fmt_tokens,
    _get_model_ids,
    _interrupt_repl_loop,
    _isatty,
    _on_context,
    _printable,
    completer,
    forced_text,
    looks_like_launch_line,
    one_shot_asker,
)
from runtime.setup import (
    CONTEXT_ENV,
    KEY_SHELL_TIMEOUT,
    ShellSeams,
    UsageError,
    apply_allow_buffer,
    apply_cli_flags,
    apply_endpoint_flags,
    apply_permission_store,
    apply_shell_choice,
    apply_tool_mode,
    context_where,
    load_config,
    print_effective_config,
)

repl_state.forward_from(__name__)  # runtime.__main__._REPL_LOOP & co. are runtime.repl_state's

__all__ = [  # the names of the module before the split (tests and older callers import them from here)
    "CONTEXT_ENV", "CONTINUE_NOTE", "EMPTY_TURN_NOTE", "LAUNCH_HINT", "TerminalAsker", "_FLAG_ARITY", "_INVISIBLE",
    "_LAUNCH_NAMES", "_flag_arity", "_fmt_tokens", "_get_model_ids", "_interrupt_repl_loop", "_isatty",
    "_legacy_config_arg", "_llm_factory", "_on_context", "_only_flags", "_printable", "apply_allow_buffer",
    "apply_permission_store", "apply_shell_choice", "apply_tool_mode", "completer", "context_where",
    "create_parser", "current_allow_buffer", "forced_text", "looks_like_launch_line", "main", "mcp_status_lines",
    "one_shot_asker", "print_allow_buffer", "print_effective_config", "register_core_commands",
    "run_allow_command", "run_interactive", "shell_banner", "step_error_message", "quiet_broken_pipe",
    "needs_ascii", "startup_banner",  # the REPL start banner (added after the split)
    "ShellSeams",  # the injected inputs of apply_shell_choice (added after the split)
]


def main() -> int:
    """Entry point; output into a closed pipe (``ai-rex ... | head``) ends quietly with 141 like a POSIX tool."""
    from rexlib.privilege import refuse_if_elevated
    refuse_if_elevated()  # rex never runs as root / Administrator
    try:
        return _main()
    except BrokenPipeError:
        quiet_broken_pipe()
        return 141


def quiet_broken_pipe(stream: Any = None) -> None:
    """Point stdout at the null device so the final flush at interpreter exit cannot raise again."""
    stream = stream if stream is not None else sys.stdout
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, stream.fileno())
        os.close(devnull)
    except (OSError, ValueError, AttributeError):
        pass


def _main() -> int:
    # cp1252/cp1251 consoles crash on box-drawing glyphs; never fail on output encoding.
    from ai_runtime_rex.core.cli.jsonl_bridge import force_utf8_stdio
    force_utf8_stdio()
    argv = sys.argv[1:]
    env_only = _env_only_mode(argv)
    code = _subcommand(argv)
    if code is not None:
        return code
    parser = create_parser()
    if bad := unknown_option_error(argv, parser):
        print(f"ai-rex: {bad}", file=sys.stderr)
        return 2
    args = parser.parse_args(argv)
    try:
        return _run(args, env_only)
    except UsageError as exc:
        print(f"ai-rex: {exc}", file=sys.stderr)
        return 2
    finally:
        from rex_tools.guard.copyhooks import session_end
        from ai_runtime_rex.core.hooks.events import safe_stop
        session_end()  # copy mode: last sync, held files saved, volume removed; mount mode: git control files check
        safe_stop(repl_state._REPL_LOOP)  # after it, so a failing stop hook cannot skip it; publishes ``stop``


def _env_only_mode(argv: list[str]) -> bool:
    """True for the plain REPL / one-shot (flags, environment, rex.config); also sets the quiet mode of the
    bridges and copies an old config folder once when the file config is used."""
    protocol_mode = bool(argv) and (argv[0] == "acp" or any(a in ("--jsonl", "--ui-jsonl", "--acp") for a in argv))
    set_quiet(protocol_mode)  # deprecation notes only in REPL / one-shot mode
    env_only = not (protocol_mode or _legacy_config_arg(argv) or any(a == "--env-file" or a.startswith("--env-file=") for a in argv)
                    or (argv and argv[0] in ("acp", "skills", "profile")))
    if not env_only and not (argv and argv[0] in ("skills", "profile")):
        from rex_tools.permissions.allow_buffer import install_dir as _install_dir
        if _install_dir() is None:  # a portable install writes nothing outside its folder
            migrate_legacy_config()  # one-time copy ~/.config/runtime -> ~/.config/ai-rex (old dir is kept)
    return env_only


def _subcommand(argv: list[str]) -> Optional[int]:
    """Run ``ai-rex acp ...``, ``ai-rex skills [show <name>]`` or ``ai-rex profile [show]``; None otherwise."""
    # `ai-rex acp ...` is the form used in editor configs. Keep the old flat CLI
    # intact; this only takes over when "acp" is the very first argument.
    if argv and argv[0] == "acp":
        from ai_runtime_rex.core.acp import main as acp_main
        return acp_main(argv[1:])

    # `ai-rex skills [show <name>]` lists the SKILL.md skills; a normal prompt otherwise.
    if argv and argv[0] == "skills" and (len(argv) == 1 or argv[1] == "show"):
        from ai_runtime_rex.core.skills.cli import run_skills
        return run_skills(argv[1:], get_config())

    # `ai-rex profile [show]` lists the instruction layers (active ones marked) or prints the composed text.
    if argv and argv[0] == "profile" and (len(argv) == 1 or argv[1] == "show"):
        from ai_runtime_rex.core.profiles.cli import run_profile
        return run_profile(argv[1:], get_config())
    return None


def _run(args: Any, env_only: bool) -> int:
    """Build the config from the parsed flags, then run the chosen mode."""
    if args.cwd:
        try:
            os.chdir(args.cwd)
        except OSError as exc:
            raise UsageError(f"cannot use --cwd: {exc}") from None
    loaded = load_config(args, env_only, fallback=get_config)
    config = loaded.config
    apply_endpoint_flags(loaded, args, env_only)
    if args.allow_buffer_list:
        return print_allow_buffer(config)
    apply_cli_flags(loaded, args)
    repl_state._CONTEXT_WHERE.clear()
    repl_state._CONTEXT_WHERE.update(context_where(loaded.selection, loaded.legacy, args.env_file))
    if args.show_config:
        print_effective_config(config, loaded.selection, loaded.origins, legacy=loaded.legacy, env_file=args.env_file)
        return 0
    tool_note = apply_tool_mode(config, flag=bool(args.unsafe_local_tools), env_only=env_only)
    skip.apply(config, args, UsageError, fallback=bool(tool_note))  # a note = the Docker-less fallback
    if args.unsafe_local_tools and not (args.jsonl or args.acp):
        print("WARNING: --unsafe-local-tools enabled. Tools run on host without Docker guard.", file=sys.stderr)
    return _dispatch(args, config, tool_note, loaded.selection.backend)


def _dispatch(args: Any, config: Config, tool_note: Optional[str], backend: Optional[str] = None) -> int:
    """--acp, --jsonl, one-shot (-i / -f / piped stdin), a prompt on the command line, or the REPL."""
    if args.acp:
        from ai_runtime_rex.core.acp import run_acp
        return run_acp(
            config,
            model=args.model,
            local_tools=args.unsafe_local_tools,
            config_path=args.config,
            env_file=args.env_file,
        )

    if args.jsonl:
        from ai_runtime_rex.core.cli import run_jsonl
        if args.session or args.continue_last:  # the bridge keeps the conversation (rex web G2)
            return run_jsonl(config, session=args.session, continue_last=args.continue_last)
        return run_jsonl(config)

    if args.input_text is not None or args.input_file is not None or (not args.prompt and not _isatty(sys.stdin)):
        return _run_oneshot(args, config)

    registry = CommandRegistry()
    register_core_commands(registry, config)
    from runtime.commands import register_runtime_commands
    register_runtime_commands(registry, config)

    if args.prompt:
        return _run_prompt(args, config, registry)
    return run_interactive(registry, config, tool_note=tool_note, backend=backend)


def _run_oneshot(args: Any, config: Config) -> int:
    from runtime.oneshot import Options, run_oneshot
    asker = None if args.non_interactive else one_shot_asker(bool(args.json))
    opts = Options(text=args.input_text, input_file=args.input_file, output=args.output, append=args.append,
                   system=args.system, as_json=bool(args.json), buffered=bool(args.no_stream),
                   max_tokens=args.max_tokens, temperature=args.temperature, no_tools=args.no_tools, asker=asker,
                   verbosity=-1 if args.quiet else args.verbose, log_file=args.log_file,
                   log_format=args.log_format, session=args.session, continue_last=args.continue_last)
    return run_oneshot(config, opts, llm_factory=_llm_factory(config))


def _run_prompt(args: Any, config: Config, registry: CommandRegistry) -> int:
    """``ai-rex "prompt"``: one chat turn, or a local command for a ``!`` prompt."""
    prompt = " ".join(args.prompt)
    if is_shell_line(prompt):
        result = run_shell(shell_command(prompt), timeout=config.get(KEY_SHELL_TIMEOUT, 120), config=config)
        if args.json:
            print(json.dumps({
                "ok": result.ok,
                "shell": True,
                "command": result.command,
                "stdout": result.stdout,
                "stderr": result.stderr,
                "exit": result.exit_code,
            }, ensure_ascii=False))
        else:
            print_shell_result(result)
        return result.exit_code
    repl_state._ASKER = one_shot_asker(bool(args.json))
    return registry.execute("chat", {"prompt": prompt})


def run_interactive(registry: CommandRegistry, config: Config, tool_note: Optional[str] = None,
                    backend: Optional[str] = None) -> int:
    """Run interactive REPL with readline support. ``backend`` (the rex.config backend name, else the endpoint
    host) is shown in the start banner."""
    from ai_runtime_rex.core.cli import ansi

    repl_state._ASKER = TerminalAsker(on_interrupt=_interrupt_repl_loop)
    from ai_runtime_rex.core.config.paths import state_home
    history_file = state_home() / "history"  # <install>/state/history for a portable install
    history_file.parent.mkdir(parents=True, exist_ok=True)
    history = HistoryManager(history_file)
    interface = ReadlineInterface(history, completer=lambda text, state: completer(text, state, registry, config))

    model = config.get("liteLLM.model", "?")
    base = config.get("liteLLM.base_url", "?")
    if _isatty(sys.stdout):
        print(startup_banner(core.__version__, model, backend or urlsplit(str(base)).netloc or base,
                             Path.cwd(), ascii_only=needs_ascii(sys.stdout)))
    else:  # a transcript (stdout piped): the plain header line
        print(ansi.bold("ai-rex") + ansi.gray(f"  model={model}  endpoint={base}"))
    if tool_note:
        print(ansi.gray(tool_note))
    print(ansi.gray(shell_banner(config)))
    print(ansi.gray(f"Commands: /help /model /models /timeout /context /reset /shell /mcp /allow /doctor{'' if config.get('cli.unsafe_local_tools') else ' /sync'} /exit  |  ! <command> runs locally  |  Ctrl+C interrupts, Ctrl+D exits"))
    print(ansi.gray("─" * min(80, ansi.term_width())))

    from ai_runtime_rex.core.cli.tty import snapshot
    restore_tty = snapshot()  # the user's terminal settings, put back after every command and at exit
    import atexit
    atexit.register(restore_tty)
    try:
        return _repl_loop(interface, registry, config, ansi, restore_tty)
    finally:
        restore_tty()


def _repl_loop(interface: Any, registry: CommandRegistry, config: Config, ansi: Any, restore_tty: Any) -> int:
    while True:
        restore_tty()
        try:
            prompt = ansi.cyan("ai-rex") + ansi.gray(" › ")
            raw = interface.read(prompt)
            line = raw.strip()
        except EOFError:
            print()
            break
        except KeyboardInterrupt:
            print()
            continue
        if line:
            _repl_line(raw, line, registry, config, ansi)
    return 0


def _repl_line(raw: str, line: str, registry: CommandRegistry, config: Config, ansi: Any) -> None:
    """One REPL line: /say, a pasted ai-rex command line, ! command, /command or a chat message."""
    said = forced_text(line)
    if said is not None:
        if said:
            _guarded(ansi, lambda: registry.execute("chat", {"prompt": said}))
        return
    if looks_like_launch_line(raw):
        print(ansi.yellow(LAUNCH_HINT))
        return
    if is_shell_line(line):
        _guarded(ansi, lambda: print_shell_result(
            run_shell(shell_command(line), timeout=config.get(KEY_SHELL_TIMEOUT, 120), config=config)),
            interrupt=False)
        return
    if not line.startswith("/"):
        _guarded(ansi, lambda: registry.execute("chat", {"prompt": line}))
        return
    parts = line[1:].split(maxsplit=1)
    cmd = parts[0] if parts else ""  # a bare "/" is an unknown command like any other
    arg_str = parts[1] if len(parts) > 1 else ""
    if cmd == "allow":  # raw text: the generic parser would eat the backslashes of Windows paths
        _guarded(ansi, lambda: run_allow_command(config, arg_str), interrupt=False)
    else:
        _guarded(ansi, lambda: registry.execute(cmd, ArgumentParser.parse(arg_str)))


def _guarded(ansi: Any, call: Any, interrupt: bool = True) -> None:
    """Run ``call``; an error is one red line. Ctrl+C ends the call with a new line (``interrupt``) or goes up."""
    try:
        call()
    except KeyboardInterrupt:
        if not interrupt:
            raise
        print()
    except Exception as e:
        print(ansi.red(f"Error: {e}"))


if __name__ == "__main__":
    sys.exit(main())
