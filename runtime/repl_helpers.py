# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""Terminal helpers of the ai-rex REPL (moved out of ``runtime/__main__.py``, cleanup plan step 10): the
permission asker, the context-size warnings, detection of pasted ai-rex command lines, and tab completion."""

from __future__ import annotations

import os
import sys
from typing import Any, Optional

from ai_runtime_rex.core.cli import ansi

from runtime import repl_state
from runtime.cli_args import _only_flags
from runtime.setup import CONTEXT_ENV

# Bidi controls and zero-width characters can reorder or hide text on screen.
_INVISIBLE = (set(range(0x200B, 0x2010)) | set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A))
              | {0xFEFF, 0x2028, 0x2029, 0x061C, 0x180E})


def _printable(text: Any) -> str:
    """``text`` with control characters (except newline and tab) shown as escapes.

    C0/C1 controls become ``\\xNN``; bidi controls and zero-width characters
    (U+200B-200F, U+202A-202E, U+2066-2069, U+FEFF), line/paragraph
    separators (U+2028, U+2029), U+061C and U+180E become ``\\uXXXX``.
    """
    out = []
    for ch in str(text):
        code = ord(ch)
        if code in _INVISIBLE:
            out.append(f"\\u{code:04x}")
        elif ch in "\n\t" or not (code < 32 or 0x7F <= code <= 0x9F):
            out.append(ch)
        elif ch == "\r":
            out.append("\\r")
        else:
            out.append(f"\\x{code:02x}")
    return "".join(out)


class TerminalAsker:
    """REPL asker: shows the pending tool call on stderr and reads y / a / n.

    Anything but an explicit yes (empty line, EOF, Ctrl+C) is a deny. Ctrl+C
    also stops the running request (``on_interrupt``). One-shot runs use it only
    when stdin and stderr are a terminal (see :func:`one_shot_asker`).
    """

    def __init__(self, input_fn: Any = None, out: Any = None, on_interrupt: Any = None) -> None:
        self._out = out if out is not None else sys.stderr
        # input() would print the question on stdout, which may be the answer file of a one-shot run.
        self._input = input_fn or self._read_line
        self._on_interrupt = on_interrupt

    def _read_line(self, prompt: str) -> str:
        self._out.write(prompt)
        self._out.flush()
        line = sys.stdin.readline()
        if not line:
            raise EOFError
        return line.rstrip("\r\n")

    def _read(self, prompt: str) -> str:
        """Read the answer; Ctrl+C raises KeyboardInterrupt even under the loop's SIGINT handler."""
        import signal
        import threading
        if threading.current_thread() is not threading.main_thread():
            return self._input(prompt)
        previous = signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            return self._input(prompt)
        finally:
            signal.signal(signal.SIGINT, previous)

    def ask(self, request: Any) -> str:
        # Everything shown comes from the model or a tool: escape control
        # characters so ANSI sequences cannot rewrite or hide the prompt.
        print(f"\nPermission needed: {_printable(request.tool)}: {_printable(request.summary)}", file=self._out)
        if request.detail:
            print(_printable(request.detail), file=self._out)
        if request.reason:
            print(f"({_printable(request.reason)})", file=self._out)
        remember = getattr(request, "remember", "")
        folder = getattr(request, "remember_folder", "")
        if remember:
            print(f"('always' is remembered in the allow buffer: {_printable(remember)})", file=self._out)
        choices = "Allow? [y] once  [a] always  "
        if folder:
            where = "the whole workspace" if folder == "." else _printable(folder) + "/"
            choices += f"[f] always for {where}  "
        try:
            answer = self._read(choices + "[N] deny: ").strip().lower()
        except EOFError:
            print("", file=self._out)
            return "deny"
        except KeyboardInterrupt:
            print("", file=self._out)
            self._interrupt()
            return "deny"
        if answer in ("y", "yes"):
            return "allow_once"
        if answer in ("a", "always"):
            return "allow_always"
        if folder and answer in ("f", "folder"):
            return "allow_always_folder"
        return "deny"

    def _interrupt(self) -> None:
        """Ctrl+C at the question: stop the running request too (errors of the callback are ignored)."""
        if callable(self._on_interrupt):
            try:
                self._on_interrupt()
            except Exception:
                pass


def _isatty(stream: Any) -> bool:
    try:
        return bool(stream is not None and stream.isatty())
    except (AttributeError, ValueError, OSError):
        return False


def one_shot_asker(as_json: bool, stdin: Any = None, stderr: Any = None) -> Any:
    """Asker for ``ai-rex "prompt"``: the terminal when someone can answer, else None (deny).

    Someone can answer when stdin and stderr are both a terminal and the
    output is not ``--json`` (a script reads that).
    """
    stdin = sys.stdin if stdin is None else stdin
    stderr = sys.stderr if stderr is None else stderr
    if as_json or not (_isatty(stdin) and _isatty(stderr)):
        return None
    return TerminalAsker(on_interrupt=_interrupt_repl_loop)


def _interrupt_repl_loop() -> None:
    """Stop the request of the current REPL loop (used by the asker on Ctrl+C)."""
    loop = repl_state._REPL_LOOP
    if loop is not None and hasattr(loop, "interrupt"):
        loop.interrupt()


def _fmt_tokens(n: int) -> str:
    if n >= 1_000_000 and n % 100_000 == 0:
        return f"{n / 1_000_000:g}M"
    if n >= 1_000:
        return f"{n // 1_000}k"
    return str(n)


def _on_context(status: dict[str, Any], quiet: bool = False) -> None:
    """Remember the newest context status; print the warning and the 32k hint once."""
    repl_state._LAST_CONTEXT.clear()
    repl_state._LAST_CONTEXT.update(status)
    if quiet:
        return
    model = status.get("model", "")
    if status.get("source") == "default" and model not in repl_state._DEFAULT_WINDOW_HINTED:
        repl_state._DEFAULT_WINDOW_HINTED.add(model)
        how = repl_state._CONTEXT_WHERE.get("how") or "set models.{model}.context_window in the configuration"
        print(
            f"Context size of model {model} is unknown (default {_fmt_tokens(status['limit'])}); "
            f"{how.format(model=model)}"
            f", or set the environment variable {CONTEXT_ENV}=<tokens>.",
            file=sys.stderr,
        )
    if status.get("warning"):
        print(
            f"Context {status['percent']}% of {_fmt_tokens(status['limit'])} (model {model}). "
            "If the work matters, switch to a model with a larger context: /model",
            file=sys.stderr,
        )


_LAUNCH_NAMES = ("ai-rex", "ai-rex.cmd", "ai-rex.exe", "ai-rex.bat", "ai-rex.sh")
LAUNCH_HINT = ("You are already inside ai-rex; this line was not sent to the model. To change the HTTP timeout "
               "use /timeout N, to change the model /model NAME; other flags need a restart. To send the line "
               "anyway, start it with a space or with /say.")


def forced_text(line: str) -> Optional[str]:
    """The text of a ``/say TEXT`` line (sent to the model as it is), else None."""
    text = line.strip()
    if text == "/say" or text.startswith(("/say ", "/say\t")):
        return text[4:].strip()
    return None


def looks_like_launch_line(line: str) -> bool:
    """True for a REPL line that is an ai-rex command line (``...\\ai-rex.cmd --timeout 600``) or consists only
    of known ai-rex flags (``--timeout 600``). A line typed with a leading space is always sent."""
    if line[:1] in (" ", "\t"):
        return False
    text = line.strip()
    words = text.split()
    if text.startswith("-"):
        return _only_flags(words)
    first = words[0].strip("\"'") if words else ""
    name = first.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if name not in _LAUNCH_NAMES:
        return False
    # "ai-rex keeps crashing, why?" is a question; a path, an extension, flags or nothing else is a command line.
    return name != "ai-rex" or "/" in first.replace("\\", "/") or len(words) == 1 or words[1].startswith("-")


_LOGO = "▟▛"  # the two-glyph T-rex head of the banner
_DOT = "·"


def startup_banner(version: str, model: Any, backend: Any, workspace: Any, ascii_only: bool = False) -> str:
    """The 2-line REPL start banner (owner's pick: the compact form in docs/design/2026-11-28-banner-variants.md)."""
    logo, dot = (">>", ".") if ascii_only else (_LOGO, _DOT)
    return (f"{ansi.cyan(logo)} {ansi.bold('rex ' + version)} {dot} {model} via {backend}\n"
            f"   {ansi.gray(str(workspace))} {dot} {ansi.cyan('/help')}")


def needs_ascii(stream: Any) -> bool:
    """True when ``stream`` cannot print the banner glyphs (its encoding) or the terminal is ``TERM=dumb``."""
    if os.environ.get("TERM") == "dumb":
        return True
    try:
        (_LOGO + _DOT).encode(getattr(stream, "encoding", None) or "ascii")
    except (LookupError, UnicodeEncodeError):
        return True
    return False


def _get_model_ids(config: Any) -> list[str]:
    if repl_state._MODEL_CACHE:
        return repl_state._MODEL_CACHE
    try:
        from ai_runtime_rex.core.llm import LiteLLMClient
        client = LiteLLMClient.from_config(config)
        repl_state._MODEL_CACHE = [m.get("id", "") for m in client.list_models() if m.get("id")]
    except Exception:
        repl_state._MODEL_CACHE = []
    return repl_state._MODEL_CACHE


def completer(text: str, state: int, registry: Any, config: Any = None) -> str | None:
    # complete /model <name>
    if config is not None:
        try:
            import readline as _rl
            line = _rl.get_line_buffer()
        except Exception:
            line = text
        if line.startswith("/model "):
            prefix = line[len("/model "):]
            models = _get_model_ids(config)
            matches = [m for m in models if m.startswith(prefix)]
            if state < len(matches):
                return matches[state]
            return None
    commands = [f"/{cmd}" for cmd in registry.list_commands()]
    matches = [cmd for cmd in commands if cmd.startswith(text)]
    if state < len(matches):
        return matches[state]
    return None
