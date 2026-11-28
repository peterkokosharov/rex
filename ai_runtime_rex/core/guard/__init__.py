# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia nemotron ultra, claude-opus-5-5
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

# Tags that older checkouts built (rex-guard before the rename; runtime/guard from an early compose layout).
OLD_IMAGES = ("rex-guard:latest", "runtime/guard:latest")


class GuardClient:
    """Client for Docker guard container."""

    def __init__(
        self,
        image: str = "ai-rex-guard:latest",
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

    @classmethod
    def from_config(cls, config: Config) -> "GuardClient":
        guard_cfg = config.get("docker_guard", {})
        return cls(
            image=guard_cfg.get("image", "ai-rex-guard:latest"),
            workspace=Path(guard_cfg.get("workspace_mount", "/workspace")).resolve()
                if guard_cfg.get("workspace_mount") else Path.cwd(),
            cpus=guard_cfg.get("cpus", "2.0"),
            memory=guard_cfg.get("memory", "4G"),
            pids_limit=guard_cfg.get("pids_limit", 100),
            allowed_domains=guard_cfg.get("allowed_domains", ""),
            network_mode=guard_cfg.get("network_mode", "none"),
        )

    def _resolve_image(self) -> str:
        """Use an older image (``rex-guard:latest``, ``runtime/guard:latest``) when ``ai-rex-guard:latest`` is not
        built yet. A configured ``docker_guard.image`` other than the default is used as it is."""
        if self.image != "ai-rex-guard:latest":
            return self.image

        def exists(name: str) -> bool:
            try:
                return subprocess.run(["docker", "image", "inspect", name], capture_output=True,
                                      timeout=30).returncode == 0
            except (OSError, subprocess.SubprocessError):
                return False

        if exists("ai-rex-guard:latest"):
            return self.image
        for old in OLD_IMAGES:
            if exists(old):
                print(f"ai-rex: image ai-rex-guard:latest not found, using the old {old} "
                      "(rebuild with: docker build -t ai-rex-guard:latest .)", file=sys.stderr)
                return old
        return self.image

    def start(self) -> None:
        """Start the guard container."""
        with self._lock:
            if self._started:
                return

            # Build docker run command
            cmd = [
                "docker", "run", "--rm", "-i",
                "--name", f"runtime-guard-{os.getpid()}",
                "--cpus", self.cpus,
                "--memory", self.memory,
                "--pids-limit", str(self.pids_limit),
                "--network", self.network_mode,
                "--read-only",
                "--tmpfs", "/tmp",
                "--tmpfs", "/var/tmp",
                "--security-opt", "no-new-privileges=true",
                "--cap-drop", "ALL",
                "--user", "1000:1000",
                "-v", f"{self.workspace}:/workspace:rw",
            ]

            # No host config / kiko mounts: ~/.config/ai-rex holds the API key and the guard
            # (bash/fs/http tool server) needs neither; a prompt-injected command must not read them.

            # Environment
            if self.allowed_domains:
                cmd.extend(["-e", f"GUARD_ALLOWED_DOMAINS={self.allowed_domains}"])
            cmd.extend(["-e", "GUARD_WORKSPACE=/workspace"])

            cmd.append(self._resolve_image())

            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,  # line buffered
            )

            # Start reader thread
            self._reader_thread = threading.Thread(target=self._read_loop, daemon=True)
            self._reader_thread.start()

            # Wait for READY notification
            self._wait_ready()
            self._started = True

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

    def _read_loop(self) -> None:
        """Read responses from guard stdout."""
        if not self._proc or not self._proc.stdout:
            return

        for line in self._proc.stdout:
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

    def _send_request(self, method: str, params: dict[str, Any], timeout: float = 30.0) -> Any:
        """Send JSON-RPC request and wait for response."""
        if not self._started:
            self.start()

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
            proc = self._proc  # read once: stop() may clear it from another thread
            if not proc or not proc.stdin:
                raise RuntimeError("Guard process not running")

            # Bounded wait for the write lock: another agent's write may be stuck on a full
            # pipe while the guard runs a long call; this call then fails like any timeout.
            if not self._write_lock.acquire(timeout=timeout):
                raise TimeoutError(f"Guard request {method} timed out after {timeout}s (waiting to write)")
            try:
                proc.stdin.write(json.dumps(request) + "\n")
                proc.stdin.flush()
            finally:
                self._write_lock.release()

            if not event.wait(timeout):
                raise TimeoutError(f"Guard request {method} timed out after {timeout}s")

            with self._pending_lock:
                result = self._results.pop(req_id, None)
            if not result:
                raise RuntimeError("No response received")

            if "error" in result:
                raise RuntimeError(f"Guard error: {result['error']['message']}")

            return result.get("result")

        finally:
            with self._pending_lock:
                self._responses.pop(req_id, None)
                self._results.pop(req_id, None)

    # --- Tool Methods ---

    def bash_exec(self, command: str, timeout: int = 30, cwd: str = ".", env: dict[str, str] | None = None) -> dict[str, Any]:
        return self._send_request("bash.exec", {
            "command": command,
            "timeout": timeout,
            "cwd": cwd,
            "env": env or {},
        }, timeout=timeout + 5)

    def fs_read(self, path: str, encoding: str = "utf-8") -> str:
        result = self._send_request("fs.read", {"path": path, "encoding": encoding})
        return result["content"]

    def fs_write(self, path: str, content: str, mode: int = 0o644) -> None:
        self._send_request("fs.write", {"path": path, "content": content, "mode": mode})

    def fs_edit(self, path: str, old_str: str, new_str: str, replace_all: bool = False) -> None:
        self._send_request("fs.edit", {
            "path": path,
            "old_str": old_str,
            "new_str": new_str,
            "replace_all": replace_all,
        })

    def fs_list(self, path: str = ".", recursive: bool = False) -> list[str]:
        result = self._send_request("fs.list", {"path": path, "recursive": recursive})
        return result["files"]

    def fs_glob(self, pattern: str, root: str = ".") -> list[str]:
        result = self._send_request("fs.glob", {"pattern": pattern, "root": root})
        return result["matches"]

    def fs_grep(self, pattern: str, path: str = ".", include: str | None = None, exclude: str | None = None) -> list[dict[str, Any]]:
        result = self._send_request("fs.grep", {
            "pattern": pattern,
            "path": path,
            "include": include,
            "exclude": exclude,
        })
        return result["matches"]

    def net_fetch(self, url: str, method: str = "GET", headers: dict[str, str] | None = None,
                  body: str | None = None, timeout: int = 30) -> dict[str, Any]:
        return self._send_request("net.fetch", {
            "url": url,
            "method": method,
            "headers": headers or {},
            "body": body,
            "timeout": timeout,
        })

    # --- Git Methods ---

    def git_status(self, cwd: str = ".") -> dict[str, Any]:
        return self._send_request("git.status", {"cwd": cwd}, timeout=15)

    def git_diff(self, cwd: str = ".", staged: bool = False, files: list[str] | None = None) -> dict[str, Any]:
        return self._send_request("git.diff", {
            "cwd": cwd,
            "staged": staged,
            "files": files,
        }, timeout=15)

    def git_add(self, files: list[str], cwd: str = ".") -> dict[str, Any]:
        return self._send_request("git.add", {"files": files, "cwd": cwd}, timeout=15)

    def git_commit(self, message: str, cwd: str = ".", author: str | None = None) -> dict[str, Any]:
        return self._send_request("git.commit", {
            "message": message,
            "cwd": cwd,
            "author": author,
        }, timeout=15)

    def git_log(self, cwd: str = ".", max_count: int = 10, oneline: bool = True) -> dict[str, Any]:
        return self._send_request("git.log", {
            "cwd": cwd,
            "max_count": max_count,
            "oneline": oneline,
        }, timeout=15)

    def git_branch(self, cwd: str = ".", all_branches: bool = False) -> dict[str, Any]:
        return self._send_request("git.branch", {
            "cwd": cwd,
            "all_branches": all_branches,
        }, timeout=15)

    def git_checkout(self, branch: str, create: bool = False, cwd: str = ".") -> dict[str, Any]:
        return self._send_request("git.checkout", {
            "branch": branch,
            "create": create,
            "cwd": cwd,
        }, timeout=15)

    def stop(self) -> None:
        """Stop the guard container."""
        with self._lock:
            if self._proc:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    self._proc.wait()
                self._proc = None
                self._started = False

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