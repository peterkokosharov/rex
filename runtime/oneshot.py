# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""``ai-rex`` one-shot mode: prompt from -i / -f / stdin, answer to stdout or a file, logs to stderr.

Exit codes: 0 ok, 1 model/runtime error, 2 usage error, 3 a tool call was denied by the permission rules,
130 interrupted.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ai_runtime_rex.core.agent import create_agent_loop
from ai_runtime_rex.core.agent.cli_hints import context_note

_MODEL_KEY = "liteLLM.model"

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_DENIED, EXIT_INTERRUPTED = 0, 1, 2, 3, 130
LOG = logging.getLogger("ai-rex")


@dataclass
class Options:
    text: Optional[str] = None            # -i
    input_file: Optional[str] = None      # -f ('-' = stdin)
    output: str = "-"                     # -o ('-' = stdout)
    append: bool = False
    system: Optional[str] = None          # --system TEXT | @file
    as_json: bool = False
    buffered: bool = False                # --no-stream: print only when complete
    max_tokens: Optional[int] = None
    temperature: Optional[float] = None
    no_tools: bool = False
    asker: Any = None
    verbosity: int = 0                    # -v count (-q = -1)
    log_file: Optional[str] = None
    log_format: str = "text"
    session: Optional[str] = None         # --session ID
    continue_last: bool = False           # --continue


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({"time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"), "level": record.levelname.lower(),
                           "msg": record.getMessage()}, ensure_ascii=False)


def setup_logging(verbosity: int, log_file: Optional[str], log_format: str, stderr: Any = None) -> None:
    """Logs go to stderr (never stdout) unless --log-file is given."""
    level = logging.ERROR if verbosity < 0 else (logging.WARNING, logging.INFO, logging.DEBUG)[min(verbosity, 2)]
    if log_file:
        handler: logging.Handler = logging.FileHandler(log_file, encoding="utf-8")
    else:
        handler = logging.StreamHandler(sys.stderr if stderr is None else stderr)
    fmt = _JsonFormatter() if log_format == "json" else logging.Formatter("ai-rex: %(levelname)s: %(message)s")
    handler.setFormatter(fmt)
    LOG.handlers[:] = [handler]
    LOG.setLevel(level)
    LOG.propagate = False


class _Tuned:
    """Wraps the LLM client to set temperature / max_tokens (the loop passes neither)."""

    def __init__(self, llm: Any, temperature: Optional[float], max_tokens: Optional[int]) -> None:
        self._llm, self._t, self._m = llm, temperature, max_tokens

    def chat_completion(self, *args: Any, **kw: Any) -> Any:
        if self._t is not None:
            kw["temperature"] = self._t
        if self._m is not None:
            kw["max_tokens"] = self._m
        return self._llm.chat_completion(*args, **kw)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._llm, name)


class _LazyFile:
    """Text sink that opens its file on the first write (UTF-8, no newline translation)."""

    def __init__(self, path: str, mode: str) -> None:
        self._path, self._mode = path, mode
        self._fh: Any = None

    def write(self, text: str) -> int:
        if self._fh is None:
            self._fh = open(self._path, self._mode, encoding="utf-8", newline="")
        written: int = self._fh.write(text)
        return written

    def flush(self) -> None:
        if self._fh is not None:
            self._fh.flush()

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()


def open_session(config: Any, session: Optional[str], continue_last: bool) -> Any:
    """The ``SessionStore`` for --session / --continue, else None. Directory: ``session.dir`` from the
    (env-only) config, default ``state_home()/sessions`` (``<install>/state/sessions``)."""
    if not session and not continue_last:
        return None
    from ai_runtime_rex.core.session import SessionStore, validate_session_id

    from ai_runtime_rex.core.config.paths import state_home
    directory = Path(str(config.get("session.dir") or state_home() / "sessions")).expanduser()
    if session:
        validate_session_id(session)
    else:
        latest = SessionStore.latest_for_cwd(directory)
        session = latest.id if latest is not None else None  # nothing to continue: start a new one
    return SessionStore(directory, session_id=session, model=str(config.get(_MODEL_KEY, "")))


def save_session(store: Any, loaded: list, messages: list) -> None:
    """Append what this run added; after a compaction (the loaded prefix changed) store a snapshot."""
    n = len(loaded)
    if len(messages) >= n and all(a is b for a, b in zip(messages[:n], loaded)):
        for msg in messages[n:]:
            store.append_message(msg)
    else:
        store.append_compact(list(messages))


def read_text_arg(value: str) -> str:
    """``@path`` reads that file, anything else is literal text."""
    if value.startswith("@") and len(value) > 1:
        return Path(value[1:]).read_text(encoding="utf-8-sig")
    return value


def read_stream(stdin: Any = None) -> str:
    stdin = sys.stdin if stdin is None else stdin
    try:
        text: str = stdin.read()
        return text
    except (OSError, ValueError):
        return ""


def piped_stdin(stdin: Any = None) -> str:
    """Stdin content when it is a pipe/file, '' for a terminal."""
    stdin = sys.stdin if stdin is None else stdin
    try:
        if stdin is None or stdin.isatty():
            return ""
    except (OSError, ValueError):
        return ""
    return read_stream(stdin)


def build_prompt(text: Optional[str], attached: str) -> str:
    attached = attached.strip("\n")
    if text and attached:
        return f"{text}\n\n{attached}"
    return text or attached


def _read_input(opts: Options, stdin: Any) -> tuple[str, Optional[str]]:
    """(attached text, extra system prompt); OSError / UnicodeDecodeError go to the caller."""
    if opts.input_file == "-":
        attached = read_stream(stdin)
    elif opts.input_file:
        attached = Path(opts.input_file).read_text(encoding="utf-8-sig")
    else:
        attached = piped_stdin(stdin)  # alone it is the prompt, with -i it is attached
    system = read_text_arg(opts.system) if opts.system else None
    return attached, system


def _prepare(config: Any, opts: Options, stdin: Any) -> tuple[Any, str, Optional[str], Any]:
    """(exit code or None, prompt, system, session store); a usage problem is logged and returns its code."""
    try:
        attached, system = _read_input(opts, stdin)
    except OSError as exc:
        LOG.error("cannot read input: %s", exc)  # NOSONAR S8572 - user-facing one-line error; a traceback is not wanted
        return EXIT_USAGE, "", None, None
    except UnicodeDecodeError as exc:
        LOG.error("cannot read input: not UTF-8 text (%s)", exc.reason)  # NOSONAR S8572 - user-facing one-line error; a traceback is not wanted
        return EXIT_USAGE, "", None, None
    try:
        store = open_session(config, opts.session, opts.continue_last)
    except (ValueError, OSError) as exc:
        LOG.error("%s", exc)  # NOSONAR S8572 - user-facing one-line error; a traceback is not wanted
        return EXIT_USAGE, "", None, None
    prompt = build_prompt(opts.text, attached)
    if not prompt:
        LOG.error("nothing to do: give -i TEXT, -f FILE, or pipe text on stdin")
        return EXIT_USAGE, "", None, None
    return None, prompt, system, store


def _open_sink(opts: Options, stdout: Any) -> Any:
    """Where the answer goes: ``stdout`` or a lazily opened ``-o`` file; None (logged) for a bad path."""
    if stdout is sys.stdout:
        try:  # the answer is data: '\n' stays '\n' on Windows too (like the -o file)
            getattr(stdout, "reconfigure")(newline="\n")
        except (AttributeError, ValueError, OSError):
            pass
    if opts.output == "-":
        return stdout
    # Opened on the first write: a run that fails before any answer never creates or truncates the file.
    try:
        target = Path(opts.output)
        if target.is_dir() or not target.parent.is_dir():
            raise OSError(f"{opts.output}: not a writable file path")
    except OSError as exc:
        LOG.error("cannot open output file: %s", exc)  # NOSONAR S8572 - user-facing one-line error; a traceback is not wanted
        return None
    return _LazyFile(opts.output, "a" if opts.append else "w")


class _Run:
    """What one run collects through the loop callbacks: streamed text, tools used, denials."""

    def __init__(self, sink: Any, live: bool, as_json: bool) -> None:
        self.sink, self.live, self.as_json = sink, live, as_json
        self.written: list[str] = []
        self.denied: list[str] = []
        self.tools_used: list[str] = []
        self.code = EXIT_OK
        self.response = ""
        self.error: Optional[str] = None

    def on_token(self, tok: str) -> None:
        if tok:
            self.written.append(tok)
            if self.live:
                self.sink.write(tok)
                self.sink.flush()

    def on_tool_start(self, name: str, args: dict) -> None:
        self.tools_used.append(name)
        LOG.info("tool: %s", name)
        LOG.debug("tool args: %s", {k: v for k, v in args.items() if not k.startswith("_")})

    def on_tool_end(self, result: Any) -> None:
        err = getattr(result, "error", None)
        if err and str(err).startswith("Permission denied"):
            self.denied.append(str(err))
            LOG.warning("denied: %s", err)


def _make_loop(config: Any, opts: Options, llm_factory: Any, run: _Run) -> Any:
    # --no-tools drops the built-in tools; MCP servers the user named explicitly stay (mcp__* only).
    mcp_on = bool(config.get("mcp.servers"))
    kw: dict[str, Any] = {}
    if opts.no_tools:
        kw["tool_names"] = ["mcp__*"] if mcp_on else []
    llm = llm_factory() if llm_factory else None
    if opts.temperature is not None or opts.max_tokens is not None:
        from ai_runtime_rex.core.llm import LiteLLMClient
        llm = _Tuned(llm or LiteLLMClient.from_config(config), opts.temperature, opts.max_tokens)
    LOG.debug("model=%s endpoint=%s", config.get(_MODEL_KEY), config.get("liteLLM.base_url"))
    loop = create_agent_loop(config, llm_client=llm, on_token=run.on_token, on_tool_start=run.on_tool_start,
                             on_tool_end=run.on_tool_end, asker=opts.asker, on_context=context_note, **kw)
    return loop


def _run_agent(config: Any, opts: Options, llm_factory: Any, run: _Run, inputs: tuple) -> None:
    """Run the loop on the prompt; sets ``run.response`` / ``run.code`` / ``run.error``."""
    prompt, system, store = inputs
    loop = None
    try:
        loop = _make_loop(config, opts, llm_factory, run)
        if system:
            loop.system_prompt += "\n\n" + system
            loop.system_prompt_no_tools += "\n\n" + system
        loaded = store.load_messages() if store is not None else []
        if loaded:
            loop.state.messages = list(loaded)
        try:
            run.response = loop.run(prompt) or ""
        finally:
            if store is not None:
                save_session(store, loaded, loop.state.messages)
    except KeyboardInterrupt:
        run.code = EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001
        # one line for the user, not a traceback
        run.error = str(exc)
        LOG.error("%s", exc)  # NOSONAR S8572 - user-facing one-line error; a traceback is not wanted
        run.code = EXIT_ERROR
    finally:
        close = getattr(loop, "close_mcp", None)
        if callable(close):
            close()  # MCP server processes end with the run


def _write_answer(config: Any, run: _Run, store: Any, started: float) -> None:
    """The answer (or the JSON report) to the sink; OSError goes to the caller."""
    sink = run.sink
    text = "".join(run.written) or run.response
    if run.as_json:
        sink.write(json.dumps({"ok": run.code == EXIT_OK, "model": config.get(_MODEL_KEY), "response": text,
                               "tools": run.tools_used, "denied": run.denied, "error": run.error,
                               "session": store.id if store is not None else None,
                               "seconds": round(time.monotonic() - started, 3)}, ensure_ascii=False) + "\n")
    elif run.code != EXIT_ERROR or text:
        if not run.live:
            sink.write(text)
        elif not run.written and run.response:
            sink.write(run.response)
        if text and not text.endswith("\n"):
            sink.write("\n")
    sink.flush()


def run_oneshot(config: Any, opts: Options, *, llm_factory: Any = None, stdin: Any = None, stdout: Any = None,
                stderr: Any = None) -> int:
    stdout = sys.stdout if stdout is None else stdout
    setup_logging(opts.verbosity, opts.log_file, opts.log_format, stderr)
    code, prompt, system, store = _prepare(config, opts, stdin)
    if code is not None:
        return int(code)
    sink = _open_sink(opts, stdout)
    if sink is None:
        return EXIT_USAGE
    run = _Run(sink, live=not opts.buffered and not opts.as_json, as_json=opts.as_json)
    started = time.monotonic()
    _run_agent(config, opts, llm_factory, run, (prompt, system, store))
    try:
        _write_answer(config, run, store, started)
    except OSError as exc:
        LOG.error("cannot write output: %s", exc)  # NOSONAR S8572 - user-facing one-line error; a traceback is not wanted
        run.code = EXIT_USAGE if run.code == EXIT_OK else run.code
    finally:
        if sink is not stdout:
            sink.close()
    if run.code == EXIT_OK and run.denied:
        return EXIT_DENIED
    return run.code
