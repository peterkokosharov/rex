# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia nemotron ultra, claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""Guard client - communicates with Docker guard container via JSON-RPC over stdio."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

from ..config import Config
from ..config.boolean import parse_bool
from .engine import DEFAULT_ENGINE, configured_name, engine_name, ensure_engine_ready
from .gitprotect import git_protect_mounts, record_git_identity, unsupported_repo_reason
from .gitwatch import GitWatch, GuardTampered, host_is_case_insensitive, report, start_watch
from .copyclient import CopyClientMixin
from .methods import GuardMethods

_GUARD_IMAGE = "ai-rex-guard:latest"

# Tags that older checkouts built (rex-guard before the rename; runtime/guard from an early compose layout).
OLD_IMAGES = ("rex-guard:latest", "runtime/guard:latest")


class GuardClient(GuardMethods, CopyClientMixin):
    """Client for Docker guard container."""

    def __init__(
        self,
        image: str = _GUARD_IMAGE,
        workspace: Optional[Path] = None,
        cpus: str = "2.0",
        memory: str = "4G",
        pids_limit: int = 100,
        allowed_domains: str = "",
        network_mode: str = "none",
    ) -> None:
        self.image = image
        self.workspace = workspace or Path.cwd()
        self.cpus = cpus
        self.memory = memory
        self.pids_limit = pids_limit
        self.allowed_domains = allowed_domains
        self.network_mode = network_mode
        self.engine = DEFAULT_ENGINE  # set by from_config: "docker", "podman" or a full path to the executable

        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        # Serialises whole request lines on stdin: two agents writing at once must not
        # interleave the bytes of two JSON lines.
        self._write_lock = threading.Lock()
        # Guards _responses/_results between the reader thread and the requesters.
        self._pending_lock = threading.Lock()
        self._request_id = 0
        self._responses: dict[int, threading.Event] = {}
        self._results: dict[int, Any] = {}
        self._reader_thread: Optional[threading.Thread] = None
        self._started = False
        # Which guard process each pending request was written to (a dead guard wakes only its own waiters).
        self._owner: dict[Any, Any] = {}
        self._generation = 0
        self._name = ""
        self._watch: Optional[GitWatch] = None

    @classmethod
    def from_config(cls, config: Config) -> "GuardClient":
        guard_cfg = config.get("docker_guard", {})
        client = cls(
            image=guard_cfg.get("image", _GUARD_IMAGE),
            workspace=Path(guard_cfg.get("workspace_mount", "/workspace")).resolve()
                if guard_cfg.get("workspace_mount") else Path.cwd(),
            cpus=str(guard_cfg.get("cpus", "2.0")),
            memory=str(guard_cfg.get("memory", "4G")),
            pids_limit=guard_cfg.get("pids_limit", 100),
            allowed_domains=guard_cfg.get("allowed_domains", ""),
            # docker_guard.network true: network_mode "" = no --network flag (the engine's default networking)
            network_mode="" if parse_bool(guard_cfg.get("network"), "docker_guard.network")
                else guard_cfg.get("network_mode", "none"),
        )
        client.engine = str(guard_cfg.get("engine") or DEFAULT_ENGINE)
        client.configure_copy(guard_cfg)  # docker_guard.mode: copy (default) or mount
        return client

    def _resolve_image(self) -> str:
        """Use an older image (``rex-guard:latest``, ``runtime/guard:latest``) when ``ai-rex-guard:latest`` is not
        built yet. A configured ``docker_guard.image`` other than the default is used as it is."""
        if self.image != _GUARD_IMAGE:
            return self.image

        def exists(name: str) -> bool:
            try:
                return subprocess.run([self.engine, "image", "inspect", name], capture_output=True,
                                      timeout=30).returncode == 0
            except (OSError, subprocess.SubprocessError):
                return False

        if exists(_GUARD_IMAGE):
            return self.image
        for old in OLD_IMAGES:
            if exists(old):
                print(f"ai-rex: image ai-rex-guard:latest not found, using the old {old} "
                      f"(rebuild with: {engine_name(self.engine)} build -t ai-rex-guard:latest .)", file=sys.stderr)
                return old
        return self.image

    def _command(self) -> list[str]:
        """The ``docker run`` argv of one guard container (a fresh name per start: a restart must not collide
        with a container that is still being removed)."""
        self._generation += 1
        self._name = f"runtime-guard-{os.getpid()}-{self._generation}"
        cmd = [
            self.engine, "run", "--rm", "-i",
            "--name", self._name,
            "--cpus", self.cpus,
            "--memory", self.memory,
            "--pids-limit", str(self.pids_limit),
            *(["--network", self.network_mode] if self.network_mode else []),  # "" = default networking
            "--read-only",
            # Paths inside the guard container, not the host's /tmp: each container gets its own empty
            # in-memory tmpfs that disappears when it stops; nothing is shared with the host or other users.
            "--tmpfs", "/tmp",  # NOSONAR S5443 - container-private tmpfs
            "--tmpfs", "/var/tmp",  # NOSONAR S5443 - container-private tmpfs
            "--security-opt", "no-new-privileges=true",
            "--cap-drop", "ALL",
            "--user", "1000:1000",
        ]
        if self.copy is None:  # legacy mount mode
            cmd.extend(["-v", f"{self.workspace}:/workspace:rw"])
            cmd.extend(git_protect_mounts(Path(self.workspace)))
        else:
            cmd.extend(self._copy_run_args())

        # No host config / kiko mounts: ~/.config/ai-rex holds the API key and the guard
        # (bash/fs/http tool server) needs neither; a prompt-injected command must not read them.

        # Environment
        if self.allowed_domains:
            cmd.extend(["-e", f"GUARD_ALLOWED_DOMAINS={self.allowed_domains}"])
        cmd.extend(["-e", "GUARD_WORKSPACE=/workspace"])

        cmd.append(self._resolve_image())
        return cmd

    def start(self) -> None:
        """Start the guard container.

        It runs in its own process group / session: Ctrl+C in the terminal goes to the foreground group
        only, so it interrupts ai-rex (which then stops the running call itself) and never kills the guard
        behind its back (that left a dead pipe: every later tool call failed with "Broken pipe").
        """
        from ..procutil import popen_group_kwargs
        with self._lock:
            if self._started:
                return

            if self.copy is None:  # legacy mount mode: the container writes the host folder, so guard .git
                refusal = unsupported_repo_reason(Path(self.workspace))  # before any container exists
                if refusal:
                    raise RuntimeError(refusal)
                record_git_identity(Path(self.workspace))  # host git refuses later if the container swapped .git
                self._arm_watch()
            ensure_engine_ready(self.engine)  # podman: start a stopped machine once
            self._prepare_copy()  # copy mode: the workspace goes into a private volume (once per session)
            self._proc = subprocess.Popen(
                self._command(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,  # line buffered
                **popen_group_kwargs(),
            )

            # Start reader thread (bound to this process: a restart gets its own reader)
            self._reader_thread = threading.Thread(target=self._read_loop, args=(self._proc,), daemon=True)
            self._reader_thread.start()

            # Wait for READY notification
            self._wait_ready()
            self._started = True

    def _arm_watch(self) -> None:
        """Snapshot the git control files of the host (see ``gitwatch``); checked after every call, before every
        git command of rex and, from the app, at session end (``gitwatch.session_end_report``)."""
        if self._watch is None:
            ws = Path(self.workspace)
            self._watch = start_watch(ws)
            if host_is_case_insensitive(ws):
                sys.stderr.write("ai-rex: this file system is case-insensitive, so the read-only .git mount does "
                                 "not cover .GIT; the git control files are watched and restored after every "
                                 "guard call.\n")

    def _tamper_check(self) -> None:
        """After a guard call: when the git control files changed, they are restored, the guard is stopped and
        every later call raises :class:`GuardTampered` (naming the files)."""
        watch = self._watch
        if watch is None:
            return
        problem = watch.check()
        if problem:
            self.stop(force=True)
            report(problem)
            raise GuardTampered(problem)

    def _alive(self) -> bool:
        """False when the guard process has exited (a fake process without ``poll`` counts as alive)."""
        proc = self._proc
        if proc is None:
            return False
        poll = getattr(proc, "poll", None)
        try:
            return poll() is None if callable(poll) else True
        except Exception:
            return False

    def _discard(self, proc: Any) -> None:
        """Forget ``proc`` (dead or unusable) so the next request starts a fresh guard."""
        with self._lock:
            if self._proc is proc:
                self._proc = None
                self._started = False
        if proc is not None:
            self._wake(proc)
            kill = getattr(proc, "kill", None)
            if callable(kill):
                try:
                    kill()
                except Exception:
                    pass

    def _wake(self, proc: Any) -> None:
        """Wake every request still waiting on ``proc``: it will never answer."""
        with self._pending_lock:
            ids = [i for i, owner in self._owner.items() if owner is proc]
            for i in ids:
                self._results.setdefault(i, {"_exited": True})
            events = [self._responses.get(i) for i in ids]
        for event in events:
            if event is not None:
                event.set()

    def _wait_ready(self, timeout: float = 10.0) -> None:
        """Return as soon as the guard answers a probe request (any answer, even an error).

        The guard sends READY=1 via sd_notify, not on stdout, so a cheap ``fs.list`` is the
        readiness signal. If it is silent for ``timeout`` seconds we proceed anyway (the real
        request then reports the failure); an exited container is an immediate error.
        """
        proc = self._proc
        if not proc or not proc.stdin:
            return
        probe_id = "ready-probe"
        event = threading.Event()
        with self._pending_lock:
            self._responses[probe_id] = event
        try:
            try:
                proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": probe_id, "method": "fs.list",
                                             "params": {"path": ".", "recursive": False}}) + "\n")
                proc.stdin.flush()
            except (OSError, ValueError):
                pass  # exited container is reported by the poll below
            start = time.monotonic()
            while time.monotonic() - start < timeout:
                if proc.poll() is not None:
                    stderr = proc.stderr.read() if proc.stderr else ""
                    raise RuntimeError(f"Guard container exited: {stderr}")
                if event.wait(0.05):
                    return
        finally:
            with self._pending_lock:
                self._responses.pop(probe_id, None)
                self._results.pop(probe_id, None)

    def _read_loop(self, proc: Any = None) -> None:
        """Read responses from guard stdout; when the guard exits, wake the requests still waiting on it."""
        proc = proc if proc is not None else self._proc
        if not proc or not proc.stdout:
            return
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    resp = json.loads(line)
                except json.JSONDecodeError:
                    continue

                # Handle response. One lookup under the lock: the requester may have timed out
                # and dropped its id meanwhile; a late answer is then ignored, never a KeyError
                # that would end this thread (and with it every agent's guard calls).
                if not isinstance(resp, dict):
                    continue
                req_id = resp.get("id")
                with self._pending_lock:
                    event = self._responses.get(req_id)
                    if event is not None:
                        self._results[req_id] = resp
                if event is not None:
                    event.set()
        except (OSError, ValueError):
            pass  # pipe closed by stop()
        finally:
            self._wake(proc)

    def _send_request(self, method: str, params: dict[str, Any], timeout: float = 30.0,
                      cancel: Any = None) -> Any:
        """One guard call, with the tamper check of the host's git control files around it."""
        if self._watch is not None and self._watch.tampered:
            raise GuardTampered(self._watch.tampered)
        try:
            return self._transport(method, params, timeout, cancel)
        finally:
            self._tamper_check()

    def _transport(self, method: str, params: dict[str, Any], timeout: float = 30.0,
                   cancel: Any = None) -> Any:
        """Send JSON-RPC request and wait for response.

        A guard that has exited (or whose pipe is broken) is replaced by a fresh one before the request is
        written; a request that was never delivered is safe to send again. ``cancel`` (a threading.Event set
        by Ctrl+C) stops the guard together with the running call and raises InterruptedError; the next
        request starts a new guard.
        """
        with self._lock:
            self._request_id += 1
            req_id = self._request_id
        event = threading.Event()
        with self._pending_lock:
            self._responses[req_id] = event

        request = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params,
        }

        try:
            self._deliver(request, event, timeout)
            self._wait_reply(event, method, timeout, cancel)
            with self._pending_lock:
                result = self._results.pop(req_id, None)
            if result and result.get("_exited"):
                raise RuntimeError(f"Guard process exited during {method}; the next call starts a new one")
            if not result:
                raise RuntimeError("No response received")

            if "error" in result:
                raise RuntimeError(f"Guard error: {result['error']['message']}")

            return result.get("result")

        finally:
            with self._pending_lock:
                self._responses.pop(req_id, None)
                self._results.pop(req_id, None)
                self._owner.pop(req_id, None)

    def _deliver(self, request: dict[str, Any], event: threading.Event, timeout: float) -> None:
        """Write ``request`` to a live guard; a guard that died before the write is replaced once."""
        req_id, method = request["id"], request["method"]
        for attempt in (1, 2):
            if not self._started or not self._alive():
                self._discard(self._proc)  # exited (old Ctrl+C, crash): start a fresh guard
                self.start()
            proc = self._proc  # read once: stop() may clear it from another thread
            if not proc or not proc.stdin:
                raise RuntimeError("Guard process not running")
            with self._pending_lock:
                self._owner[req_id] = proc
                self._results.pop(req_id, None)  # a retry after a dead guard woke this request
                event.clear()

            # Bounded wait for the write lock: another agent's write may be stuck on a full
            # pipe while the guard runs a long call; this call then fails like any timeout.
            if not self._write_lock.acquire(timeout=timeout):
                raise TimeoutError(f"Guard request {method} timed out after {timeout}s (waiting to write)")
            try:
                proc.stdin.write(json.dumps(request) + "\n")
                proc.stdin.flush()
                return
            except (OSError, ValueError):  # BrokenPipeError, write to a closed file
                if attempt == 2:
                    raise RuntimeError("Guard process not running (broken pipe after a restart)") from None
                self._discard(proc)  # exited between the check and the write: not delivered, send again
            finally:
                self._write_lock.release()

    def _wait_reply(self, event: threading.Event, method: str, timeout: float, cancel: Any) -> None:
        """Wait for the reader thread to set ``event``; Ctrl+C (``cancel``) stops the guard with the call."""
        deadline = time.monotonic() + timeout
        while not event.is_set():
            if cancel is not None and cancel.is_set():
                self.stop(force=True)  # the running call dies with its container
                raise InterruptedError(f"Guard request {method} interrupted")
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"Guard request {method} timed out after {timeout}s")
            event.wait(min(0.1, left) if cancel is not None else left)

    def stop(self, force: bool = False) -> None:
        """Stop the guard container (``force``: at once, for Ctrl+C; else stdin EOF and SIGTERM first)."""
        with self._lock:
            proc, name = self._proc, self._name
            self._proc = None
            self._started = False
        if proc is None:
            return
        self._wake(proc)
        killed = force
        try:
            if proc.stdin:
                proc.stdin.close()  # EOF: the guard's request loop ends
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=1 if force else 5)
        except subprocess.TimeoutExpired:
            killed = True
        except Exception:
            pass
        if killed:
            try:
                proc.kill()
                proc.wait(timeout=5)
            except Exception:
                pass
            if name:  # a killed `docker run` client can leave its container running the command
                self._docker_rm(name)

    def _docker_rm(self, name: str) -> None:
        try:
            subprocess.run([self.engine, "rm", "-f", name], stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=15)
        except (OSError, subprocess.SubprocessError):
            pass

    def __enter__(self) -> "GuardClient":
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.stop()


def get_guard_client(config: Optional[Config] = None) -> GuardClient:
    """Get or create the one process-wide guard client (shared by every agent)."""
    global _guard_client
    with _guard_client_lock:  # tools create it lazily, possibly from several agent threads
        if _guard_client is None:
            if config is None:
                from ..config import get_config
                config = get_config()
            _guard_client = GuardClient.from_config(config)
        return _guard_client


_guard_client: Optional[GuardClient] = None
_guard_client_lock = threading.Lock()


# Import sandbox module
from .sandbox import (
    SandboxManager,
    MountSpec,
    WorktreeHandle,
    FileMergeLock,
    RedisMergeLock,
    get_sandbox_manager,
)