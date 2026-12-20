# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""The seam between rex_tools and the program that hosts it.

The tools need five things from outside: a settings object, the folder for their own files, the list of folders
that are rex's own (protected from tool writes), an audit log, and HTTP. The host hands them in with ``configure``;
every lookup happens at call time, so a later ``configure`` (or a test patch behind a hook) takes effect at once.
Without a host everything has a working default: an empty settings dict, ``~/.config/ai-rex``, a JSONL audit file,
``rexlib``'s stdlib HTTP client and ``ssl.create_default_context``.
"""

from __future__ import annotations

import importlib
import json
import os
import ssl
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Protocol


class Config(Protocol):
    """What the tools read from settings: ``get(key, default)`` and ``set(key, value)``."""

    def get(self, key: str, default: Any = None) -> Any: ...

    def set(self, key: str, value: Any) -> None: ...


class HttpResponse(Protocol):
    """What the web tools use of an answer: the status code and the body."""

    status: int

    def read(self) -> bytes: ...


class HttpClient(Protocol):
    """One ``request`` call; ``rexlib``'s StdlibHttp and ``kikolib.http`` clients both fit."""

    def request(self, method: str, url: str, headers: Any = None, body: Any = None,
                timeout: Any = None, stream: bool = False) -> HttpResponse: ...


class _DictConfig:
    """The default settings: a plain dict."""

    def __init__(self) -> None:
        self._values: dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self._values.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self._values[key] = value


def _default_home() -> Path:
    explicit = os.environ.get("AI_REX_STATE_DIR")
    return Path(explicit).expanduser() if explicit else Path.home() / ".config" / "ai-rex"


class _JsonlAudit:
    """The default audit writer: one JSON object per line, appended."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def log(self, action: str, resource: str, outcome: str, user: str = "",
            details: dict[str, Any] | None = None) -> None:
        entry = {"timestamp": datetime.now().isoformat(), "action": action, "resource": resource,
                 "outcome": outcome, "user": user or os.environ.get("USER", "unknown"), "details": details or {}}
        with self._lock, open(self.path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


Hook = Callable[..., Any] | str | None


class _HttpFactory:
    """``http.client()`` of the host (an object with ``request(method, url, headers=, timeout=)``)."""

    @staticmethod
    def client() -> HttpClient:
        hook = _hook("http_factory")
        if hook is not None:
            return hook()  # type: ignore[no-any-return]
        from rexlib.providers.http import StdlibHttp
        return StdlibHttp()


_default_config = _DictConfig()
_hooks: dict[str, Any] = {"get_config": None, "state_home": None, "own_roots_base": None, "audit_logger": None,
                          "http_factory": None, "ca_context": None}
http = _HttpFactory()


def _hook(name: str) -> Callable[..., Any] | None:
    hook = _hooks[name]
    if isinstance(hook, str):
        module, _, attr = hook.partition(":")
        return getattr(importlib.import_module(module), attr)  # type: ignore[no-any-return]
    return hook  # type: ignore[no-any-return]


def configure(*, get_config: Hook = None, state_home: Hook = None, own_roots_base: Hook = None,
              audit_logger: Hook = None, http_factory: Hook = None, ca_context: Hook = None) -> None:
    """Register host hooks; a hook left out (None) keeps its current value. A hook is a callable or the text
    ``"package.module:name"``, looked up again on every call (so a patch on that name takes effect)."""
    given = {"get_config": get_config, "state_home": state_home, "own_roots_base": own_roots_base,
             "audit_logger": audit_logger, "http_factory": http_factory, "ca_context": ca_context}
    _hooks.update({name: hook for name, hook in given.items() if hook is not None})


def reset() -> None:
    """Back to the defaults (tests)."""
    for name in _hooks:
        _hooks[name] = None


def get_config() -> Config:
    """The settings object of the host (an empty dict-backed one by default)."""
    hook = _hook("get_config")
    return hook() if hook is not None else _default_config


def state_home() -> Path:
    """The folder for rex's own files (audit log, permission stores, copy sessions)."""
    hook = _hook("state_home")
    return hook() if hook is not None else _default_home()


def own_roots_base() -> list[Path]:
    """The folders (and files) that are rex's own, before the caller adds its extras."""
    hook = _hook("own_roots_base")
    return list(hook()) if hook is not None else [_default_home()]


def ca_context() -> ssl.SSLContext:
    """The TLS context for outgoing HTTPS (the host may add its operating-system certificate store)."""
    hook = _hook("ca_context")
    return hook() if hook is not None else ssl.create_default_context()


class AuditLogger:
    """``AuditLogger(path).log(action, resource, outcome, user=, details=)``: the host's logger, else a JSONL file."""

    def __init__(self, audit_file: Path) -> None:
        hook = _hook("audit_logger")
        self._impl = hook(audit_file) if hook is not None else _JsonlAudit(audit_file)

    def log(self, action: str, resource: str, outcome: str, user: str = "",
            details: dict[str, Any] | None = None) -> None:
        self._impl.log(action, resource, outcome, user=user, details=details)
