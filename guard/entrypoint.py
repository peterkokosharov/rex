# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia nemotron ultra, claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""Docker Guard - JSON-RPC entrypoint for sandboxed tool execution."""

from __future__ import annotations

import json
import os
import sys
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable

import kikolib as _kikolib  # from PyPI: pip install in the image (Dockerfile), a venv on the host

# kikolib>=0.3.1,<0.4 only, like ai_runtime_rex.core._check_kikolib.
_kv = str(getattr(_kikolib, "__version__", "unknown"))
_kp = _kv.split(".")
if _kp[:2] != ["0", "3"] or not (len(_kp) > 2 and _kp[2].isdigit() and int(_kp[2]) >= 1):
    raise ImportError(f"rex needs kikolib>=0.3.1,<0.4; found {_kv} at {getattr(_kikolib, '__file__', '?')}")

from kikolib import factory, posix  # noqa: E402

from guard.wsstate import WorkspaceError, _CopyState  # noqa: E402


class GuardError(Exception):
    """Base guard error."""
    def __init__(self, code: int, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


class JSONRPCServer:
    """JSON-RPC 2.0 server over stdio."""

    def __init__(self) -> None:
        self._methods: dict[str, Callable] = {}
        self._running = False
        self._lock = threading.Lock()

    def register(self, name: str) -> Callable[[Callable], Callable]:
        def decorator(func: Callable) -> Callable:
            self._methods[name] = func
            return func
        return decorator

    def handle_request(self, line: str) -> str | None:
        """Handle a single JSON-RPC request. Returns response or None for notifications."""
        try:
            req = json.loads(line)
        except json.JSONDecodeError as e:
            return self._error_response(None, -32700, f"Parse error: {e}")

        # Notification (no id) - no response
        if "id" not in req:
            self._handle_notification(req)
            return None

        # Request
        return self._handle_request(req)

    def _handle_notification(self, req: dict[str, Any]) -> None:
        method = req.get("method")
        if method in self._methods:
            try:
                self._methods[method](**req.get("params", {}))
            except Exception:
                pass  # Ignore errors in notifications

    def _handle_request(self, req: dict[str, Any]) -> str:
        req_id = req["id"]
        method = req.get("method")
        params = req.get("params", {})

        if method not in self._methods:
            return self._error_response(req_id, -32601, f"Method not found: {method}")

        try:
            result = self._methods[method](**params)
            return self._success_response(req_id, result)
        except GuardError as e:
            return self._error_response(req_id, e.code, e.message)
        except Exception as e:
            return self._error_response(req_id, -32603, f"Internal error: {type(e).__name__}")

    def _success_response(self, req_id: Any, result: Any) -> str:
        return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result}, ensure_ascii=False)

    def _error_response(self, req_id: Any, code: int, message: str) -> str:
        return json.dumps({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}, ensure_ascii=False)

    def serve_stdio(self) -> None:
        """Serve requests from stdin, write responses to stdout."""
        self._running = True
        posix.sd_notify("READY=1")

        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            response = self.handle_request(line)
            if response is not None:
                print(response, flush=True)


# --- Tool Handlers ---

def _safe_path(base: Path, path: str) -> Path:
    """Resolve path relative to base, ensure it's within base."""
    root = base.resolve()
    target = (root / path).resolve()
    try:
        target.relative_to(root)  # component-wise: /workspace2 is NOT inside /workspace
    except ValueError:
        raise GuardError(-32001, f"Path traversal attempt: {path}") from None
    return target


def _check_network_policy(url: str) -> bool:
    """Check if network access is allowed for URL."""
    # "*.x.org" / ".x.org" / "x.org." all mean x.org and its subdomains; FQDN trailing dots are dropped
    allowed_domains = [d.strip().lstrip("*.").rstrip(".").lower()
                       for d in os.environ.get("GUARD_ALLOWED_DOMAINS", "").split(",")]
    allowed_domains = [d for d in allowed_domains if d]  # an empty entry must never match
    if not allowed_domains:
        return False
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    # exact host or a real subdomain (dot boundary): evilexample.com must not match example.com
    return any(host == d or host.endswith("." + d) for d in allowed_domains)


def _proc_result(proc: subprocess.CompletedProcess) -> dict[str, Any]:
    return {"exit_code": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}


class _Tools:
    """The JSON-RPC methods of the guard, confined to ``workspace`` (one method per RPC name, see METHODS)."""

    METHODS = {
        "bash.exec": "bash_exec", "fs.read": "fs_read", "fs.write": "fs_write", "fs.edit": "fs_edit",
        "fs.list": "fs_list", "fs.glob": "fs_glob", "fs.grep": "fs_grep", "net.fetch": "net_fetch",
        "git.status": "git_status", "git.diff": "git_diff", "git.add": "git_add", "git.commit": "git_commit",
        "git.log": "git_log", "git.branch": "git_branch", "git.checkout": "git_checkout",
        "ws.changes": "ws_changes", "ws.ack": "ws_ack",
    }

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.copy = _CopyState(workspace)

    def ws_changes(self, max_file_bytes: int = 4 << 20) -> dict[str, Any]:
        """Copy mode: files added, modified or deleted since the last ack (see :class:`_CopyState`)."""
        try:
            return {"changes": self.copy.changes(int(max_file_bytes))}
        except WorkspaceError as e:
            raise GuardError(e.code, e.message) from None

    def ws_ack(self, entries: list[dict[str, Any]]) -> dict[str, Any]:
        """Copy mode: the host dealt with these listed entries."""
        try:
            return {"acked": self.copy.ack(entries)}
        except WorkspaceError as e:
            raise GuardError(e.code, e.message) from None

    def bash_exec(self, command: str, timeout: int = 30, cwd: str = ".", env: dict[str, str] | None = None) -> dict[str, Any]:
        work_dir = _safe_path(self.workspace, cwd)
        run_env = {**os.environ, **(env or {})}
        try:
            proc = subprocess.run(
                command, shell=True, cwd=work_dir, env=run_env, stdin=subprocess.DEVNULL,
                capture_output=True, text=True, timeout=timeout
            )
            return _proc_result(proc)
        except subprocess.TimeoutExpired as e:
            return {
                "exit_code": -1,
                "stdout": e.stdout or "",
                "stderr": f"Timeout after {timeout}s",
            }
        except Exception as e:
            raise GuardError(-32002, f"Bash execution failed: {e}")

    def fs_read(self, path: str, encoding: str = "utf-8") -> dict[str, Any]:
        target = _safe_path(self.workspace, path)
        try:
            content = target.read_text(encoding=encoding)
            return {"content": content}
        except FileNotFoundError:
            raise GuardError(-32003, f"File not found: {path}")
        except Exception as e:
            raise GuardError(-32004, f"Read failed: {e}")

    def fs_write(self, path: str, content: str, mode: int = 0o644) -> dict[str, Any]:
        target = _safe_path(self.workspace, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.write_text(content, encoding="utf-8")
            target.chmod(mode)
            return {"ok": True}
        except Exception as e:
            raise GuardError(-32005, f"Write failed: {e}")

    def fs_edit(self, path: str, old_str: str, new_str: str, replace_all: bool = False) -> dict[str, Any]:
        target = _safe_path(self.workspace, path)
        try:
            content = target.read_text(encoding="utf-8")
            if old_str not in content:
                raise GuardError(-32006, "old_str not found in file")
            if not replace_all and content.count(old_str) > 1:
                raise GuardError(-32007, "old_str occurs multiple times, use replace_all=true")
            new_content = content.replace(old_str, new_str) if replace_all else content.replace(old_str, new_str, 1)
            target.write_text(new_content, encoding="utf-8")
            return {"ok": True}
        except GuardError:
            raise
        except Exception as e:
            raise GuardError(-32008, f"Edit failed: {e}")

    def fs_list(self, path: str = ".", recursive: bool = False) -> dict[str, Any]:
        target = _safe_path(self.workspace, path)
        try:
            if recursive:
                files = []
                for root, _dirs, filenames in os.walk(target):
                    files.extend(str(Path(root).relative_to(target) / f) for f in filenames)
                return {"files": files}
            return {"files": [f.name for f in target.iterdir()]}
        except Exception as e:
            raise GuardError(-32009, f"List failed: {e}")

    def fs_glob(self, pattern: str, root: str = ".") -> dict[str, Any]:
        import glob
        target = _safe_path(self.workspace, root)
        try:
            matches = glob.glob(str(target / pattern), recursive="**" in pattern)
            rel_matches = [str(Path(m).relative_to(target)) for m in matches]
            return {"matches": rel_matches}
        except Exception as e:
            raise GuardError(-32010, f"Glob failed: {e}")

    def fs_grep(self, pattern: str, path: str = ".", include: str | None = None, exclude: str | None = None) -> dict[str, Any]:
        import re
        target = _safe_path(self.workspace, path)
        try:
            regex = re.compile(pattern)
            matches: list[dict[str, Any]] = []
            for root, _dirs, filenames in os.walk(target):
                for f in filenames:
                    if (include and not Path(f).match(include)) or (exclude and Path(f).match(exclude)):
                        continue
                    _grep_one(Path(root) / f, target, regex, matches)
            return {"matches": matches}
        except Exception as e:
            raise GuardError(-32011, f"Grep failed: {e}")

    def net_fetch(self, url: str, method: str = "GET", headers: dict[str, str] | None = None,
                  body: str | None = None, timeout: int = 30) -> dict[str, Any]:
        if not _check_network_policy(url):
            raise GuardError(-32012, f"Network access denied for: {url}")

        from kikolib import http
        factory.choose("http", override="stdlib")
        client = http.client()
        try:
            resp = client.request(method, url, headers=headers, body=body.encode() if body else None, timeout=timeout)
            return {
                "status": resp.status,
                "headers": dict(resp.headers.items()),
                "body": resp.read().decode("utf-8", errors="replace"),
            }
        except Exception as e:
            raise GuardError(-32013, f"Network fetch failed: {e}")

    # --- Git methods ---

    def _git(self, work_dir: Path, args: list[str], code: int, what: str) -> dict[str, Any]:
        """Run ``git ARGS`` in ``work_dir`` (10 s); a failure to run is GuardError ``code`` "Git WHAT failed"."""
        try:
            proc = subprocess.run(["git", *args], cwd=work_dir, stdin=subprocess.DEVNULL, capture_output=True,
                                  text=True, timeout=10)
            return _proc_result(proc)
        except Exception as e:
            raise GuardError(code, f"Git {what} failed: {e}")

    def git_status(self, cwd: str = ".") -> dict[str, Any]:
        """Get git status."""
        work_dir = _safe_path(self.workspace, cwd)
        return self._git(work_dir, ["status", "--porcelain"], -32020, "status")

    def git_diff(self, cwd: str = ".", staged: bool = False, files: list[str] | None = None) -> dict[str, Any]:
        """Get git diff."""
        work_dir = _safe_path(self.workspace, cwd)
        args = ["diff"] + (["--cached"] if staged else []) + (["--"] + files if files else [])
        return self._git(work_dir, args, -32021, "diff")

    def git_add(self, files: list[str], cwd: str = ".") -> dict[str, Any]:
        """Stage files for commit."""
        work_dir = _safe_path(self.workspace, cwd)
        return self._git(work_dir, ["add"] + files, -32022, "add")

    def git_commit(self, message: str, cwd: str = ".", author: str | None = None) -> dict[str, Any]:
        """Create a commit."""
        work_dir = _safe_path(self.workspace, cwd)
        args = ["commit", "-m", message] + (["--author", author] if author else [])
        return self._git(work_dir, args, -32023, "commit")

    def git_log(self, cwd: str = ".", max_count: int = 10, oneline: bool = True) -> dict[str, Any]:
        """Get git log."""
        work_dir = _safe_path(self.workspace, cwd)
        args = ["log"] + (["--oneline"] if oneline else []) + ["-n", str(max_count)]
        return self._git(work_dir, args, -32024, "log")

    def git_branch(self, cwd: str = ".", all_branches: bool = False) -> dict[str, Any]:
        """List branches."""
        work_dir = _safe_path(self.workspace, cwd)
        return self._git(work_dir, ["branch"] + (["-a"] if all_branches else []), -32025, "branch")

    def git_checkout(self, branch: str, create: bool = False, cwd: str = ".") -> dict[str, Any]:
        """Checkout or create branch."""
        work_dir = _safe_path(self.workspace, cwd)
        return self._git(work_dir, ["checkout"] + (["-b"] if create else []) + [branch], -32026, "checkout")


def _grep_one(filepath: Path, target: Path, regex: Any, matches: list[dict[str, Any]]) -> None:
    """Append the matching lines of one file; an unreadable file is skipped."""
    try:
        content = filepath.read_text(encoding="utf-8", errors="ignore")
        for i, line in enumerate(content.splitlines(), 1):
            if regex.search(line):
                rel = filepath.relative_to(target)
                matches.append({"file": str(rel), "line": i, "content": line.strip()})
    except Exception:
        return


def create_server(workspace: Path, copy_mode: bool = False) -> JSONRPCServer:
    """Create configured JSON-RPC server. ``copy_mode``: the workspace is a copy; record its state first."""
    server = JSONRPCServer()
    tools = _Tools(workspace)
    if copy_mode:
        tools.copy.ensure_snapshot()
    for name, attr in _Tools.METHODS.items():
        server.register(name)(getattr(tools, attr))
    return server


def main() -> int:
    """Entry point for guard container."""
    workspace = Path(os.environ.get("GUARD_WORKSPACE", "/workspace")).resolve()
    workspace.mkdir(parents=True, exist_ok=True)

    # PID 1 in a container ignores SIGTERM without a handler: `docker stop` and the client's terminate()
    # would wait for the kill timeout.
    import signal
    signal.signal(signal.SIGTERM, lambda signum, frame: sys.exit(143))

    server = create_server(workspace, copy_mode=os.environ.get("GUARD_COPY") == "1")
    server.serve_stdio()
    return 0


if __name__ == "__main__":
    sys.exit(main())