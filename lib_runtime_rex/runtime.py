# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``Runtime``: one agent conversation with a profile and an optional database; ``run()``: the same as a prompt.

``Runtime`` prints nothing unless ``Config(banner=True)``, installs no signal handler and no atexit hook (it sits
on ``ai_runtime_rex.api.Agent``). With ``db`` set, every turn is written to the rexlib store: the session record
``{"name", "model", "profile", "turns": [{"user", "answer"}, ...]}`` under ``Config.session`` and one audit event
``{"kind": "rex.turn", "session", "outcome"}``. Resuming a conversation from the database is a later step.
"""

from __future__ import annotations

import sqlite3
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional, TextIO

from ai_runtime_rex import __version__

from .config import Config, ConfigError
from .profile import Profile, load_profile

EXIT_WORDS = {"exit", "quit", "/exit", "/quit"}


def _refuse_foreign(path: Path) -> None:
    """A non-empty database without rexlib's ``schema_version`` table (e.g. kiko.db) is refused before rexlib
    opens it: rexlib would switch its journal to WAL (a header write) before it refuses it."""
    if not path.is_file() or path.stat().st_size == 0:
        return
    try:
        con = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
        try:
            tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        finally:
            con.close()
    except sqlite3.Error as exc:
        raise ConfigError(f"db {path}: not readable as SQLite ({exc})") from None
    if tables and "schema_version" not in tables:
        raise ConfigError(f"db {path}: not a rex database (another program's store); use a file of its own")


def _open_store(cfg: Config) -> Any:
    path = cfg.db_path()
    if path is None:
        return None
    from rexlib.storage import SqliteStorage, StorageError

    _refuse_foreign(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        return SqliteStorage(path)
    except (OSError, ValueError, StorageError) as exc:  # e.g. kiko.db: not a rexlib store, never written to
        raise ConfigError(f"db {path}: {exc}") from None


class Runtime:
    """``Runtime(cfg).start()`` or ``with Runtime(cfg) as rex:``; then ``ask`` / ``stream``; ``stop()`` at the end."""

    def __init__(self, config: Optional[Config] = None, **fields: Any) -> None:
        self.config = replace(config, **fields) if config is not None else Config(**fields)
        self.profile: Optional[Profile] = None
        self._agent: Any = None
        self._store: Any = None
        self._turns: list[dict[str, str]] = []

    # -- life cycle --
    def start(self) -> "Runtime":
        """Load the profile, open the database, build the agent; print the banner when asked. Idempotent."""
        if self._agent is not None:
            return self
        from ai_runtime_rex.api import Agent

        cfg = self.config
        self.profile = load_profile(cfg.profile) if cfg.profile is not None else None
        api_key = cfg.api_key()
        self._store = _open_store(cfg)
        try:
            self._agent = Agent(model=cfg.model, port=None if cfg.base_url else cfg.port, base_url=cfg.base_url,
                                api_key=api_key, tools=list(self.profile.tools) if self.profile else [],
                                config_overrides=self.profile.overrides() if self.profile else None)
        except BaseException:
            self._close_store()
            raise
        if cfg.banner:
            print(self.banner(), flush=True)
        return self

    def stop(self) -> None:
        """Release MCP connections and close the database. Safe to call twice."""
        agent, self._agent = self._agent, None
        if agent is not None:
            agent.close()
        self._close_store()

    def _close_store(self) -> None:
        store, self._store = self._store, None
        if store is not None:
            store.close()

    def __enter__(self) -> "Runtime":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    # -- conversation --
    def _require(self) -> Any:
        if self._agent is None:
            raise RuntimeError("Runtime is not started: call start() or use 'with Runtime(cfg) as rex:'")
        return self._agent

    def ask(self, text: str) -> str:
        """One user message; blocks and returns the final answer. LLM errors raise (and are audited)."""
        return "".join(self.stream(text))

    def stream(self, text: str) -> Iterator[str]:
        """Yield the answer text as it arrives; the turn is written to the database when it ends."""
        agent = self._require()
        parts: list[str] = []
        outcome = "error"
        try:
            for chunk in agent.stream(text):
                parts.append(chunk)
                yield chunk
            outcome = "ok"
        finally:
            self._record(text, "".join(parts), outcome)

    def reset(self) -> None:
        """Forget the conversation so far (the database keeps what was written)."""
        self._require().reset()
        self._turns = []

    def _record(self, text: str, answer: str, outcome: str) -> None:
        if self._store is None:
            return
        if outcome == "ok":
            self._turns.append({"user": text, "answer": answer})
            self._store.save_session(self.config.session, {
                "name": self.config.name, "model": self.config.model,
                "profile": self.profile.name if self.profile else None, "turns": self._turns})
        self._store.append_audit({"kind": "rex.turn", "session": self.config.session, "outcome": outcome})

    # -- display --
    def status(self) -> dict[str, Any]:
        """Model, endpoint, tools and profile for a status line (never a key)."""
        out = dict(self._require().status())
        out.update(profile=self.profile.name if self.profile else None,
                   db=str(self.config.db_path()) if self.config.db is not None else None)
        return out

    def banner(self) -> str:
        cfg = self.config
        where = cfg.base_url or f"127.0.0.1:{cfg.port}"
        profile = self.profile.name if self.profile else "none"
        db = cfg.db_path() if cfg.db is not None else "memory"
        return f">> {cfg.name} {__version__} . {cfg.model} via {where} . profile {profile} . db {db}"


def _prompt_loop(rex: Runtime, stdin: TextIO, stdout: TextIO) -> None:
    interactive = stdin.isatty() if hasattr(stdin, "isatty") else False
    while True:
        if interactive:
            stdout.write(f"{rex.config.name}> ")
            stdout.flush()
        line = stdin.readline()
        if not line:
            return
        text = line.strip()
        if not text:
            continue
        if text.lower() in EXIT_WORDS:
            return
        try:
            for chunk in rex.stream(text):
                stdout.write(chunk)
                stdout.flush()
        except (RuntimeError, OSError) as exc:  # one failed turn (gateway down, model error) ends only the turn
            stdout.write(f"error: {exc}")
        stdout.write("\n")
        stdout.flush()


def run(config: Optional[Config] = None, *, stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None,
        **fields: Any) -> int:
    """A blocking prompt: banner, one line = one turn, ``exit`` / EOF / Ctrl+C end it. Returns the exit code
    (0 = normal end, 2 = bad config); a bad config is one line on stderr."""
    if config is None:
        fields.setdefault("banner", True)
    try:
        rex = Runtime(config, **fields)
        with rex:
            _prompt_loop(rex, stdin or sys.stdin, stdout or sys.stdout)
    except ConfigError as exc:
        print(f"{fields.get('name', 'rex')}: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("", file=stdout or sys.stdout)
    return 0
