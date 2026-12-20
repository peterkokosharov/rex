# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""The guard's JSON-RPC tool calls, one thin method each (moved out of guard/__init__.py, no change).

:class:`GuardClient` inherits them; it supplies the transport, ``_send_request``.
"""

from __future__ import annotations

from typing import Any


class GuardMethods:
    """Tool calls of the guard; ``_send_request`` is provided by :class:`GuardClient`."""

    def _send_request(self, method: str, params: dict[str, Any], timeout: float = 30.0,
                      cancel: Any = None) -> Any:
        raise NotImplementedError

    # --- Tool Methods ---

    def bash_exec(self, command: str, timeout: int = 30, cwd: str = ".", env: dict[str, str] | None = None,
                  cancel: Any = None) -> dict[str, Any]:
        extra = {"cancel": cancel} if cancel is not None else {}
        return self._send_request("bash.exec", {
            "command": command,
            "timeout": timeout,
            "cwd": cwd,
            "env": env or {},
        }, timeout=timeout + 5, **extra)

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

    # --- Change list of the copy volume (see guard.sync) ---

    def ws_changes(self, max_file_bytes: int) -> list[dict[str, Any]]:
        result = self._send_request("ws.changes", {"max_file_bytes": max_file_bytes}, timeout=120)
        return result["changes"]

    def ws_ack(self, entries: list[dict[str, Any]]) -> None:
        self._send_request("ws.ack", {"entries": entries}, timeout=60)
