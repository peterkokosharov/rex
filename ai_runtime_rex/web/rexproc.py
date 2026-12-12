# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""One rex child process driven by JSON lines over stdin/stdout.

Start (design section 3, D1, D5): ``<python> -m runtime --jsonl --cwd <workspace> --allow-buffer 1024 [--model M]
[--base-url URL] [--local-tools] [--session ID | --continue]``. The child starts in the rex install folder, so
``runtime`` is found there (``-m`` puts that absolute folder first on ``sys.path``; no PYTHONPATH) and the
workspace is never on the import path; ``--cwd`` then moves it into the workspace. ``--allow-buffer`` gives the
page the "Always for <folder>" answer (R8: without it, plain ``--jsonl`` keeps "Always" as an exact rule).
Engine settings left empty are the child's own (``AI_REX_*``; note: ``--jsonl`` does not read rex.config).
Key rule (F2): ``AI_REX_API_KEY`` is passed on as ``AI_REX_LITELLM__API_KEY`` (the name ``--jsonl`` reads); with no
key and a loopback endpoint the child gets the placeholder ``local-no-key``. "Always" answers live in the child's memory
only (``AI_REX_PERMISSIONS__PERSIST=false``, ``AI_REX_PERMISSIONS__ALLOW_BUFFER_PERSIST=false``, no store file).

Every JSON object rex writes on stdout is handed to `on_event` as it is. Other stdout lines and stderr lines become
{"type": "log", "stream": "stdout|stderr", "text": ...}; the end of the process becomes {"type": "exit", "code": N}.
"""
import json
import logging
import os
import re
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlsplit

from ai_runtime_rex.cli.paths import install_dir
from ai_runtime_rex.textmask import mask_text
from ai_runtime_rex.web import findexe

log = logging.getLogger("rex.web")

MAX_LINE = 4 * 1024 * 1024     # one JSON line from rex (a long final answer fits)
STOP_GRACE = 3.0               # seconds rex gets to answer "bye" before the process tree is killed
ALLOW_BUFFER = 1024            # --allow-buffer for the child (R8)
LOCAL_KEY = "local-no-key"     # placeholder key for a loopback endpoint (D5, F2)
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # creationflags CREATE_NO_WINDOW: no console window pops up


class RexError(Exception):
    """Message is safe to show to the user."""


def check_endpoint(endpoint: Any) -> str:
    """The endpoint must be an http(s) URL with a host. Returns it without a trailing slash."""
    if not isinstance(endpoint, str):
        raise RexError("endpoint missing")
    e = endpoint.strip().rstrip("/")
    try:
        u = urlsplit(e)
    except ValueError:
        raise RexError("endpoint is not a URL") from None
    if u.scheme not in ("http", "https") or not u.hostname:
        raise RexError("endpoint must be an http:// or https:// URL")
    return e


def python_exe(configured: str, environ: Optional[Mapping[str, str]] = None) -> str:
    """The Python that runs rex: the configured one (absolute path, or a bare name looked up on the absolute PATH
    entries only), else the Python running rex web."""
    if not configured:
        return sys.executable
    p = Path(configured).expanduser()
    if p.is_absolute():
        if not p.is_file():
            raise RexError("python not found: %s" % configured)
        return str(p)
    if any(c in configured for c in "/\\:"):
        raise RexError("python must be a bare name or an absolute path: %s" % configured)
    environ = os.environ if environ is None else environ
    found = findexe.which(configured, path=environ.get("PATH"))
    if not found:
        raise RexError("python not found on PATH: %s" % configured)
    return found


def _workspace(workspace: str) -> str:
    if not workspace:
        raise RexError("workspace missing")
    ws = Path(workspace).expanduser()
    if not ws.is_absolute():
        raise RexError("workspace must be an absolute path")
    if not ws.is_dir():
        raise RexError("workspace is not a folder: %s" % ws)
    return str(ws.resolve())


def _engine_flags(endpoint: str, model: str, local_tools: bool, session: Optional[str],
                  continue_last: bool) -> list[str]:
    flags = []
    if model:
        if any(ord(c) < 0x20 for c in model) or len(model) > 200:
            raise RexError("model invalid")
        flags += ["--model", model]
    if endpoint:
        flags += ["--base-url", endpoint]
    if local_tools:
        flags.append("--local-tools")
    if session:
        if not SESSION_ID.fullmatch(session):
            raise RexError("invalid session id")
        flags += ["--session", session]
    elif continue_last:
        flags.append("--continue")
    return flags


def is_loopback(endpoint: str) -> bool:
    try:
        host = (urlsplit(endpoint).hostname or "") if endpoint else ""
    except ValueError:
        return False
    return host in ("localhost", "::1") or host.startswith("127.")


# ``--jsonl`` reads its settings from the AI_REX_<SECTION>__<KEY> names, not from the short CLI names
# (AI_REX_API_KEY, AI_REX_BASE_URL are read only by the plain REPL / one-shot); live-checked 2026-12-12.
KEY_VAR, URL_VAR = "AI_REX_LITELLM__API_KEY", "AI_REX_LITELLM__BASE_URL"
# Never passed on: PYTHONPATH (the rex folder is the start folder) and the permission store files ("Always" in the
# web child lives in memory only, review H1).
DROPPED = ("PYTHONPATH", "AI_REX_PERMISSIONS__STORE_FILE", "AI_REX_PERMISSIONS_FILE")


def child_env(environ: Mapping[str, str], endpoint: str) -> dict[str, str]:
    """The child's environment: no PYTHONPATH, no old RUNTIME_LITELLM__* names, absolute PATH entries only, UTF-8;
    the short key / endpoint names passed on under the names ``--jsonl`` reads; the loopback key placeholder
    (D5); ``permissions.persist`` and ``permissions.allow_buffer_persist`` off and no store file, so an "Always"
    answer (exact rule or allow buffer) lasts only for this child and never reaches disk (review H1); the engine's
    run history file is the null device (review M-b; the chat itself is kept only with --session / --continue)."""
    env = {k: v for k, v in environ.items() if k not in DROPPED and not k.startswith("RUNTIME_LITELLM__")}
    if not env.get(KEY_VAR) and env.get("AI_REX_API_KEY"):
        env[KEY_VAR] = env["AI_REX_API_KEY"]
    if not env.get(URL_VAR) and env.get("AI_REX_BASE_URL"):
        env[URL_VAR] = env["AI_REX_BASE_URL"]
    if not env.get(KEY_VAR) and is_loopback(endpoint or env.get(URL_VAR, "")):
        env[KEY_VAR] = LOCAL_KEY
    env["AI_REX_PERMISSIONS__PERSIST"] = "false"
    env["AI_REX_PERMISSIONS__ALLOW_BUFFER_PERSIST"] = "false"
    env["AI_REX_SESSION__HISTORY_FILE"] = os.devnull  # no engine run history (full tool results; review M-b)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PATH"] = findexe.safe_path(env.get("PATH"), env)
    return env


@dataclass
class Child:
    """What one rex child is started with (the page's choices; empty = the child's own default)."""
    workspace: str
    endpoint: str = ""
    model: str = ""
    session: Optional[str] = None
    continue_last: bool = False
    rex_root: Optional[str] = None   # folder that holds the ``runtime`` package (default: the rex install folder)


def build_command(cfg: Any, child: Child,
                  environ: Optional[Mapping[str, str]] = None) -> tuple[list[str], dict[str, str], str]:
    """(argv, env, cwd) for one rex process. Pure apart from the python lookup and folder checks."""
    env_in = dict(os.environ if environ is None else environ)
    endpoint = check_endpoint(child.endpoint) if child.endpoint else ""
    ws = _workspace(child.workspace)
    argv = [python_exe(cfg.python, env_in), "-m", "runtime", "--jsonl", "--cwd", ws,
            "--allow-buffer", str(ALLOW_BUFFER)]
    argv += _engine_flags(endpoint, (child.model or "").strip(), cfg.local_tools, child.session, child.continue_last)
    root = str(child.rex_root) if child.rex_root else str(install_dir())
    return argv, child_env(env_in, endpoint), root


_JOB = None
_JOB_LOCK = threading.Lock()


def new_job() -> Any:
    """A Windows job object that kills every process in it when its handle is closed (also when rex web dies).
    Returns the handle, or None."""
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class IoCounters(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("Io", IoCounters), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = Extended()
    info.Basic.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        k32.CloseHandle(job)
        return None
    return job


def assign_job(proc: Any, job: Any = None) -> bool:
    """Put a started process into the job (the shared one by default). True on success; failure is not fatal."""
    global _JOB
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        with _JOB_LOCK:
            if job is None:
                if _JOB is None:
                    _JOB = new_job()
                job = _JOB
        if not job:
            return False
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        return bool(k32.AssignProcessToJobObject(job, int(proc._handle)))
    except (OSError, AttributeError, TypeError, ValueError):
        return False


def _kill_tree(proc: Any) -> None:
    """Kill the process and everything it started. On POSIX the group is killed even when the leader is already
    gone: its children may still run."""
    try:
        if sys.platform == "win32":
            if proc.poll() is not None:
                return
            taskkill = os.path.join(findexe.system_root(), "System32", "taskkill.exe")
            subprocess.run([taskkill, "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=10,
                           check=False, creationflags=NO_WINDOW)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


class RexProcess:
    """A running rex. `on_event(dict)` is called from reader threads."""

    def __init__(self, argv: list[str], env: dict[str, str], cwd: str,
                 on_event: Callable[[dict[str, Any]], None]) -> None:
        self.on_event = on_event
        self._write_lock = threading.Lock()
        self._closed = False
        kw: dict[str, Any] = {}
        if os.name == "nt":
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kw["start_new_session"] = True
        try:
            self.proc: Any = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, **kw)
        except OSError as exc:
            raise RexError("rex could not be started: %s" % exc.strerror) from None
        assign_job(self.proc)         # Windows: the tree dies with rex web
        self._out = threading.Thread(target=self._read_stdout, daemon=True)
        self._err = threading.Thread(target=self._read_stderr, daemon=True)
        self._out.start()
        self._err.start()

    @property
    def pid(self) -> int:
        return int(self.proc.pid)

    @property
    def running(self) -> bool:
        return self.proc.poll() is None

    def send(self, obj: dict[str, Any]) -> bool:
        """Write one JSON line to rex. False when rex is gone."""
        line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        with self._write_lock:
            if self._closed or self.proc.poll() is not None:
                return False
            try:
                self.proc.stdin.write(line)
                self.proc.stdin.flush()
                return True
            except (OSError, ValueError):
                return False

    def _read_stdout(self) -> None:
        try:
            for raw in iter(lambda: self.proc.stdout.readline(MAX_LINE + 1), b""):
                text = raw.decode("utf-8", "replace").rstrip("\r\n")
                if not text.strip():
                    continue
                try:
                    obj = json.loads(text) if len(raw) <= MAX_LINE else None
                except ValueError:
                    obj = None
                if isinstance(obj, dict) and isinstance(obj.get("type"), str):
                    self.on_event(obj)
                else:
                    self.on_event({"type": "log", "stream": "stdout", "text": mask_text(text)[:2000]})
        except (OSError, ValueError):
            pass
        code = self.proc.wait()
        self._err.join(2)
        self.on_event({"type": "exit", "code": code})

    def _read_stderr(self) -> None:
        try:
            for raw in iter(lambda: self.proc.stderr.readline(65536), b""):
                text = raw.decode("utf-8", "replace").rstrip("\r\n")
                if text.strip():
                    self.on_event({"type": "log", "stream": "stderr", "text": mask_text(text)[:2000]})
        except (OSError, ValueError):
            pass

    def stop(self, grace: float = STOP_GRACE) -> None:
        """Say bye, wait a moment, then kill the process tree."""
        self.send({"type": "bye"})
        with self._write_lock:
            self._closed = True
            try:
                self.proc.stdin.close()
            except (OSError, ValueError):
                pass
        try:
            self.proc.wait(grace)
        except subprocess.TimeoutExpired:
            pass
        _kill_tree(self.proc)
