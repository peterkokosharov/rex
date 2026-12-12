# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""Session management - JSONL persistence with checkpoints."""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from ai_runtime_rex.textmask import mask_deep, mask_text
from ..llm import ChatMessage
from ..agent.state import AgentState, CheckpointManager


@dataclass
class SessionEntry:
    """Single session entry (JSONL line)."""
    timestamp: str
    type: str  # "user", "assistant", "tool", "system", "checkpoint"
    data: dict[str, Any]
    session_id: str

    def to_jsonl(self) -> str:
        return json.dumps({
            "timestamp": self.timestamp,
            "type": self.type,
            "data": self.data,
            "session_id": self.session_id,
        }, ensure_ascii=False)

    @classmethod
    def from_jsonl(cls, line: str) -> "SessionEntry":
        data = json.loads(line)
        return cls(
            timestamp=data["timestamp"],
            type=data["type"],
            data=data["data"],
            session_id=data["session_id"],
        )


class SessionManager:
    """Manages session persistence and history."""

    def __init__(self, history_file: Path, checkpoint_dir: Path | None = None) -> None:
        self.history_file = history_file
        self.history_file.parent.mkdir(parents=True, exist_ok=True)
        self.session_id = str(uuid.uuid4())[:8]
        self._entries: list[SessionEntry] = []
        # Several agents (parent and sub-agents) may append from different threads.
        self._append_lock = threading.Lock()
        self._load()

        self.checkpoint_manager = None
        if checkpoint_dir:
            self.checkpoint_manager = CheckpointManager(checkpoint_dir)

    def _load(self) -> None:
        """Load existing history."""
        if self.history_file.exists():
            for line in self.history_file.read_text(encoding="utf-8").strip().split("\n"):
                if line.strip():
                    try:
                        self._entries.append(SessionEntry.from_jsonl(line))
                    except json.JSONDecodeError:
                        pass

    def append(self, entry_type: str, data: dict[str, Any]) -> None:
        """Add entry to session."""
        entry = SessionEntry(
            timestamp=datetime.now().isoformat(),
            type=entry_type,
            data=data,
            session_id=self.session_id,
        )
        with self._append_lock:
            self._entries.append(entry)
            self._write_entry(entry)

    def _write_entry(self, entry: SessionEntry) -> None:
        """Write single entry to JSONL file."""
        with open(self.history_file, "a", encoding="utf-8") as f:
            f.write(entry.to_jsonl() + "\n")

    def get_history(self, limit: int | None = None) -> list[SessionEntry]:
        """Get session history."""
        if limit:
            return self._entries[-limit:]
        return self._entries

    def get_messages(self) -> list[ChatMessage]:
        """Reconstruct messages from history."""
        messages = []
        for entry in self._entries:
            if entry.type in ("user", "assistant", "tool", "system"):
                messages.append(ChatMessage(**entry.data))
        return messages

    def save_state(self, state: AgentState) -> Path | None:
        """Save agent state checkpoint."""
        if self.checkpoint_manager:
            return self.checkpoint_manager.save_checkpoint(state)
        return None

    def load_latest_state(self) -> AgentState | None:
        """Load latest agent state from checkpoint."""
        if self.checkpoint_manager:
            latest = self.checkpoint_manager.latest_checkpoint()
            if latest:
                return self.checkpoint_manager.load_checkpoint(latest.name)
        return None

    def new_session(self) -> str:
        """Start a new session."""
        self.session_id = str(uuid.uuid4())[:8]
        self._entries = []
        return self.session_id

    def export_json(self, path: Path) -> None:
        """Export full session as JSON."""
        data = {
            "session_id": self.session_id,
            "entries": [
                {
                    "timestamp": e.timestamp,
                    "type": e.type,
                    "data": e.data,
                }
                for e in self._entries
            ],
        }
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def default_sessions_dir() -> Path:
    """Directory for per-session files (config ``session.dir``)."""
    from ..config import get_config
    from ..config.paths import state_home
    return Path(get_config().get("session.dir") or state_home() / "sessions").expanduser()


@dataclass
class SessionInfo:
    """Summary of one stored session (for listing)."""
    id: str
    path: Path
    cwd: str
    model: str
    started: str
    updated: str
    title: str
    messages: int
    turns: int = 0  # user messages


_SESSION_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,80}")


def validate_session_id(session_id: str) -> str:
    """Return the id when it is a safe file stem, else raise ValueError (no path separators, dots, etc.)."""
    if not isinstance(session_id, str) or _SESSION_ID_RE.fullmatch(session_id) is None:
        raise ValueError(f"invalid session id: {session_id!r}")
    return session_id


def _read_lines(path: Path) -> list[dict[str, Any]]:
    """Parse a session file; bad lines (e.g. a torn last write) are skipped."""
    out: list[dict[str, Any]] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def _replay(records: list[dict[str, Any]]) -> tuple[list[ChatMessage], str, int]:
    """Rebuild (messages, title, message count) from records.

    A ``compact`` record replaces everything before it.
    """
    messages: list[ChatMessage] = []
    title = ""
    for rec in records:
        kind = rec.get("type")
        try:
            if kind == "message":
                messages.append(ChatMessage.from_dict(rec["m"]))
            elif kind == "compact":
                snapshot: list[ChatMessage] = []
                for m in rec["messages"]:
                    try:
                        snapshot.append(ChatMessage.from_dict(m))
                    except (KeyError, TypeError, AttributeError, ValueError):
                        continue  # skip only the bad message, keep the rest of the snapshot
                messages = snapshot
            elif kind == "title" and not title:
                title = str(rec.get("title", ""))
        except (KeyError, TypeError, AttributeError):
            continue
    return messages, title, len(messages)


class SessionStore:
    """One JSONL file per session: ``<dir>/<id>.jsonl``.

    Lines: ``meta`` (first), ``message`` (one per ChatMessage, exact replay
    including tool calls and results), ``compact`` (snapshot after a
    compaction; replay starts from the last one) and ``title``.
    """

    def __init__(self, directory: Path | str, session_id: str | None = None,
                 cwd: str | None = None, model: str = "") -> None:
        self.directory = Path(directory)
        if session_id is not None:
            validate_session_id(session_id)
        if os.name == "posix":
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        else:
            self.directory.mkdir(parents=True, exist_ok=True)
        self.id = session_id or datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        self.path = self.directory / f"{self.id}.jsonl"
        self._titled = False
        if self.path.exists():
            self._titled = any(r.get("type") == "title" for r in _read_lines(self.path))
        else:
            self._write({"type": "meta", "id": self.id, "cwd": cwd or os.getcwd(),
                         "model": model, "started": datetime.now().isoformat()})

    def _write(self, rec: dict[str, Any]) -> None:
        prefix = ""
        try:
            with open(self.path, "rb") as f:
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    prefix = "\n"  # torn last line: do not glue onto it
        except OSError:
            pass
        with open(self.path, "a", encoding="utf-8", newline="\n") as f:
            f.write(prefix + json.dumps(rec, ensure_ascii=False) + "\n")

    def append_message(self, msg: ChatMessage) -> None:
        """Store one message; secret-looking values are masked in the file (``mask_deep``)."""
        self._write({"type": "message", "m": mask_deep(msg.to_dict())})
        if not self._titled and msg.role == "user" and msg.content:
            first = mask_text(msg.content.strip().splitlines()[0])[:80] if msg.content.strip() else ""
            if first:
                self._write({"type": "title", "title": first})
                self._titled = True

    def append_compact(self, messages: list[ChatMessage]) -> None:
        self._write({"type": "compact", "messages": [mask_deep(m.to_dict()) for m in messages]})

    def meta(self) -> dict[str, Any]:
        """The file's ``meta`` record ({} when missing)."""
        return next((r for r in _read_lines(self.path) if r.get("type") == "meta"), {})

    def load_messages(self) -> list[ChatMessage]:
        return _replay(_read_lines(self.path))[0]

    @classmethod
    def open(cls, directory: Path | str, session_id: str) -> "SessionStore":
        """Open an existing session to keep appending; FileNotFoundError if absent."""
        validate_session_id(session_id)
        path = Path(directory) / f"{session_id}.jsonl"
        if not path.exists():
            raise FileNotFoundError(f"session not found: {session_id}")
        return cls(directory, session_id=session_id)

    @staticmethod
    def list_sessions(directory: Path | str) -> list[SessionInfo]:
        """All sessions, newest update first."""
        d = Path(directory)
        if not d.is_dir():
            return []
        infos: list[SessionInfo] = []
        mtimes: dict[Path, int] = {}
        for p in d.glob("*.jsonl"):
            recs = _read_lines(p)
            meta = next((r for r in recs if r.get("type") == "meta"), None)
            if meta is None:
                continue
            try:
                mtime_ns = p.stat().st_mtime_ns
            except OSError:
                continue  # vanished or unreadable between glob and stat
            msgs, title, count = _replay(recs)
            mtimes[p] = mtime_ns
            infos.append(SessionInfo(
                id=p.stem, path=p,  # the file name is the id SessionStore opens
                cwd=str(meta.get("cwd", "")), model=str(meta.get("model", "")),
                started=str(meta.get("started", "")),
                updated=datetime.fromtimestamp(mtime_ns / 1e9).isoformat(),
                title=title, messages=count, turns=sum(1 for m in msgs if m.role == "user"),
            ))
        infos.sort(key=lambda i: (mtimes[i.path], i.id), reverse=True)
        return infos

    @staticmethod
    def latest_for_cwd(directory: Path | str, cwd: str | None = None) -> SessionInfo | None:
        """Most recently updated session whose cwd equals ``cwd`` (default: current)."""
        want = os.path.normcase(os.path.abspath(cwd or os.getcwd()))
        for info in SessionStore.list_sessions(directory):
            if info.cwd and os.path.normcase(os.path.abspath(info.cwd)) == want:
                return info
        return None


def sessions_dir(config: Any) -> Path:
    """Folder of the session files: ``session.dir`` from ``config``, default ``state_home()/sessions``."""
    from ..config.paths import state_home
    return Path(str(config.get("session.dir") or state_home() / "sessions")).expanduser()


def open_session(config: Any, session: Optional[str], continue_last: bool) -> Optional[SessionStore]:
    """The ``SessionStore`` for --session / --continue, else None (one-shot and ``--jsonl``).

    ``--session ID`` opens or creates ID (ValueError for a bad id); ``--continue`` the latest session of the
    current folder, or a new one when there is none.
    """
    if not session and not continue_last:
        return None
    directory = sessions_dir(config)
    if session:
        validate_session_id(session)
    else:
        latest = SessionStore.latest_for_cwd(directory)
        session = latest.id if latest is not None else None  # nothing to continue: start a new one
    return SessionStore(directory, session_id=session, model=str(config.get("liteLLM.model", "")))


def save_session(store: Any, loaded: list, messages: list) -> None:
    """Append what this run added; after a compaction (the loaded prefix changed) store a snapshot."""
    n = len(loaded)
    if len(messages) >= n and all(a is b for a, b in zip(messages[:n], loaded)):
        for msg in messages[n:]:
            store.append_message(msg)
    else:
        store.append_compact(list(messages))


def create_session_manager(
    history_path: str | None = None,
    checkpoint_dir: str | None = None,
) -> SessionManager:
    """Factory function to create session manager from config paths."""
    from ..config import get_config
    config = get_config()

    from ..config.paths import state_home
    history_file = Path(history_path or config.get("session.history_file")
                        or state_home() / "history.jsonl").expanduser()
    checkpoint_path = Path(checkpoint_dir).expanduser() if checkpoint_dir else None

    return SessionManager(history_file, checkpoint_path)