# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The engine of ``rex cli`` as a child process: ``python -P -m runtime --jsonl --cwd <workspace>``.

The same approach as rex web (design 2026-12-12 D1): the child is exactly ``ai-rex --jsonl``, so the gate, the
rules and the hooks stay the engine's; the UI only shows the questions and sends the answers back. Wire format:
the docstring of ``ai_runtime_rex/core/cli/jsonl_bridge.py`` (not imported here: the TUI never imports the engine).

Stdlib only. ``EngineChild`` reads the child's stdout on a thread (``on_event(dict)`` is called on that thread; the
chat controller posts it to the UI thread), keeps the tail of its stderr for error messages and dies with the UI
(``procgroup``). ``resolve_settings`` / ``build_command`` / ``build_env`` say what the child is started with; the
key value is only ever put into the child's environment, never into a command line, a log or a message.
"""

from __future__ import annotations

import collections
import contextlib
import json
import os
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlsplit

from . import procgroup

DEFAULT_BASE_URL = "http://127.0.0.1:4000"
DEFAULT_MODEL = "sonnet"
NO_KEY = "local-no-key"  # the HTTP client insists on a key; a loopback gateway ignores it
KEY_VARIABLES = ("AI_REX_API_KEY", "KIKO_API_KEY", "LITELLM_API_KEY")  # read by NAME; the first one set is used
ENGINE_KEY_VARIABLE = "AI_REX_LITELLM__API_KEY"  # what ``--jsonl`` reads (the bridge does not use rex.config keys)
CLOSE_GRACE = 1.5  # seconds a child gets after ``bye`` before it is killed
STDERR_LINES = 12


@dataclass(frozen=True)
class ChatOptions:
    """What the user chose on the ``rex cli`` command line (empty = not chosen)."""
    model: str = ""
    base_url: str = ""
    workspace: str = ""
    local_tools: bool = False


@dataclass(frozen=True)
class EngineSettings:
    """The resolved start of the child (no key value in here)."""
    model: str
    base_url: str
    workspace: str
    local_tools: bool = False


def first_word(text: str) -> str:
    """First whitespace-separated word of a ``--show-config`` value ('' for none)."""
    parts = (text or "").split()
    return parts[0] if parts else ""


def resolve_settings(opts: ChatOptions, rows: Mapping[str, str], cwd: str) -> EngineSettings:
    """Flag > ``rex rt --show-config`` rows (they already hold environment > rex.config > default) > built-in."""
    base = opts.base_url or first_word(rows.get("base_url", "")) or DEFAULT_BASE_URL
    model = opts.model or first_word(rows.get("model", "")) or DEFAULT_MODEL
    return EngineSettings(model, base, opts.workspace or cwd, opts.local_tools)


def is_loopback(url: str) -> bool:
    """True when URL points at this machine."""
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return False
    return host in ("localhost", "::1") or host.startswith("127.")


def backend_label(url: str) -> str:
    """Short name of the backend for the status line: ``kiko :4000`` for the local default, else ``host:port``."""
    try:
        u = urlsplit(url)
        host, port = u.hostname or url, u.port
    except ValueError:
        return url
    if is_loopback(url) and port == 4000:
        return "kiko :4000"
    return f"{host}:{port}" if port else host


def build_command(settings: EngineSettings, python: Optional[str] = None) -> list[str]:
    """The child's command line (no secrets)."""
    cmd = [python or sys.executable, "-P", "-m", "runtime", "--jsonl", "--base-url", settings.base_url,
           "--model", settings.model, "--cwd", settings.workspace]
    if settings.local_tools:
        cmd.append("--local-tools")
    return cmd


def build_env(settings: EngineSettings, environ: Mapping[str, str]) -> dict[str, str]:
    """The child's environment: ours, the source folder on PYTHONPATH, and the key (read by name) it needs."""
    env = dict(environ)
    root = str(Path(__file__).resolve().parent.parent.parent)  # the folder that holds ai_runtime_rex
    env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    if not env.get(ENGINE_KEY_VARIABLE):
        key = next((env[name].strip() for name in KEY_VARIABLES if env.get(name, "").strip()), "")
        if key:
            env[ENGINE_KEY_VARIABLE] = key
        elif is_loopback(settings.base_url):
            env[ENGINE_KEY_VARIABLE] = NO_KEY
    return env


class EngineChild:
    """One running ``--jsonl`` child. ``command`` and ``env`` come from ``build_command`` / ``build_env``."""

    def __init__(self, command: list[str], env: Mapping[str, str], cwd: str,
                 on_event: Callable[[dict], None], on_exit: Callable[[int, str], None]) -> None:
        self.command, self.env, self.cwd = command, dict(env), cwd
        self.on_event, self.on_exit = on_event, on_exit
        self.proc: Optional[subprocess.Popen] = None
        self.group: Optional[procgroup.Group] = None
        self.stderr_tail: collections.deque[str] = collections.deque(maxlen=STDERR_LINES)
        self._write_lock = threading.Lock()
        self._closing = False

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self) -> None:
        """Start the child and its reader threads; raises OSError when it cannot be started."""
        self.proc = subprocess.Popen(
            self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env,
            cwd=self.cwd, **procgroup.popen_kwargs())
        self.group = procgroup.Group(self.proc)
        self._stderr_reader = threading.Thread(target=self._read_stderr, daemon=True, name="rex-engine-stderr")
        self._stderr_reader.start()
        threading.Thread(target=self._read_stdout, daemon=True, name="rex-engine-stdout").start()

    def send(self, message: dict[str, Any]) -> bool:
        """Write one JSON line to the child; False when it is gone."""
        if self.proc is None or self.proc.stdin is None:
            return False
        line = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            with self._write_lock:
                self.proc.stdin.write(line)
                self.proc.stdin.flush()
        except (OSError, ValueError):
            return False
        return True

    def _read_stdout(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        for raw in self.proc.stdout:
            try:
                item = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue  # a stray non-JSON line is not an event
            if isinstance(item, dict):
                self.on_event(item)
        code = self.proc.wait()
        self._stderr_reader.join(2.0)  # the reason the engine printed must be in the tail before the exit is reported
        if not self._closing:
            self.on_exit(code, "\n".join(self.stderr_tail))

    def _read_stderr(self) -> None:
        assert self.proc is not None and self.proc.stderr is not None
        for raw in self.proc.stderr:
            text = raw.decode("utf-8", "replace").rstrip()
            if text:
                self.stderr_tail.append(text)

    def close(self, grace: Optional[float] = None) -> None:
        """Say ``bye``, give the child ``grace`` seconds (default ``CLOSE_GRACE``), then kill it and everything it
        started."""
        grace = CLOSE_GRACE if grace is None else grace
        self._closing = True
        if self.proc is None:
            return
        self.send({"type": "bye"})
        with contextlib.suppress(OSError, ValueError):
            if self.proc.stdin is not None:
                self.proc.stdin.close()
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.proc.wait(grace)
        if self.group is not None:
            self.group.kill()  # also after a clean exit: the child may have left grandchildren behind
            self.group.close()
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.proc.wait(5)


class ChildLauncher:
    """Resolves the settings (slow: ``rows_fn`` runs a ``--show-config`` child, so call it off the UI thread), probes
    the backend (``probe_fn``) and starts the engine; the front-end passes both functions."""

    def __init__(self, opts: ChatOptions, rows_fn: Callable[[], Mapping[str, str]],
                 probe_fn: Callable[[str], tuple[bool, str]],
                 environ: Optional[Mapping[str, str]] = None, cwd: Optional[str] = None) -> None:
        self.opts = opts
        self.rows_fn, self.probe_fn = rows_fn, probe_fn
        self.environ = os.environ if environ is None else environ
        self.cwd = cwd or str(Path.cwd())

    def settings(self) -> EngineSettings:
        rows: Mapping[str, str] = {}
        if not (self.opts.model and self.opts.base_url):  # both given: nothing to ask rex.config
            rows = self.rows_fn()
        return resolve_settings(self.opts, rows, self.cwd)

    def probe(self, settings: EngineSettings) -> tuple[bool, str]:
        return self.probe_fn(settings.base_url)

    def make(self, settings: EngineSettings, on_event: Callable[[dict], None],
             on_exit: Callable[[int, str], None]) -> EngineChild:
        return EngineChild(build_command(settings), build_env(settings, self.environ), settings.workspace,
                           on_event, on_exit)

