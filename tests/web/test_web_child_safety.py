# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""The web child's safety settings, tested in the real web configuration (review of S2b-S4: H1, M-b)."""
import os
import sys

import pytest

from ai_runtime_rex.core.agent.gate import ALLOW_ALWAYS_FOLDER
from ai_runtime_rex.core.config import config as config_mod
from ai_runtime_rex.core.config.config import Config
from ai_runtime_rex.core.permissions import allow_buffer as ab
from ai_runtime_rex.core.permissions.rules import PermissionRules
from ai_runtime_rex.web.config import Config as WebConfig
from ai_runtime_rex.web.rexproc import Child, build_command


class Asker:
    def __init__(self, answer):
        self.answer = answer
        self.requests = []

    def ask(self, request):
        self.requests.append(request)
        return self.answer


@pytest.fixture
def child(tmp_path, monkeypatch):
    """The AI_REX_* variables a web child gets, put into this process; a clean config and buffer registry."""
    ws = tmp_path / "ws"
    (ws / "src" / "pkg").mkdir(parents=True)
    (ws / "src" / "pkg" / "a.py").write_text("x", encoding="utf-8")
    state = tmp_path / "state"
    given = {"AI_REX_STATE_DIR": str(state), "AI_REX_PERMISSIONS__STORE_FILE": str(tmp_path / "store.yaml"),
             "AI_REX_PERMISSIONS_FILE": str(tmp_path / "store2.yaml"), "AI_REX_PERMISSIONS__PERSIST": "true"}
    _, env, _ = build_command(WebConfig(python=sys.executable), Child(str(ws)), given)
    for key in [k for k in os.environ if k.startswith(("AI_REX_", "RUNTIME_"))]:
        monkeypatch.delenv(key)
    for key, value in env.items():
        if key.startswith("AI_REX_"):
            monkeypatch.setenv(key, value)
    monkeypatch.setattr(ab, "_REGISTRY", {})
    monkeypatch.setattr(config_mod, "_config", None)
    monkeypatch.chdir(ws)
    return ws, state, env, tmp_path


def _gate(answer):
    cfg = Config.load()
    cfg.set("permissions.allow_buffer_size", 1024)       # what --allow-buffer 1024 sets in the child
    cfg.set("permissions.defaults", {"read": "ask"})
    cfg.set("cli.unsafe_local_tools", True)
    asker = Asker(answer)
    from ai_runtime_rex.core.agent.loop import AgentLoop
    loop = AgentLoop.__new__(AgentLoop)   # the agent loop's own gate wiring (persist, store file, buffer)
    loop.tools, loop.session_manager, loop.config = {}, None, cfg
    loop._on_notice = lambda kind, text: None
    loop._setup_gate(cfg, None, asker)
    return loop.gate, asker


def _read(path):
    return "fileops", {"operation": "read", "path": path}


def test_store_file_variables_are_not_passed_to_the_child(child):
    _, _, env, _ = child
    assert "AI_REX_PERMISSIONS__STORE_FILE" not in env and "AI_REX_PERMISSIONS_FILE" not in env
    assert env["AI_REX_PERMISSIONS__PERSIST"] == "false" and env["AI_REX_PERMISSIONS__ALLOW_BUFFER_PERSIST"] == "false"


def test_always_for_the_folder_lasts_only_for_the_child_and_never_reaches_disk(child):
    ws, state, _, tmp = child
    gate, asker = _gate(ALLOW_ALWAYS_FOLDER)
    assert gate.check(*_read("src/pkg/a.py")).allowed
    assert asker.requests[0].remember_folder == "src/pkg"
    asker.answer = "deny"
    assert gate.check(*_read("src/pkg/b.py")).allowed and len(asker.requests) == 1   # remembered in memory
    asker.answer = "allow_always"
    gate.check("webfetch", {"url": "https://example.com/x"})                         # an exact-rule answer too
    ab._flush_all()                                                                    # what happens at exit
    fresh, fresh_asker = _gate("deny")                                                 # a new child
    assert not fresh.check(*_read("src/pkg/b.py")).allowed and len(fresh_asker.requests) == 1
    written = [p for p in tmp.rglob("*") if p.is_file() and "src" not in p.parts]
    assert written == [], written
    assert not (ws / ".ai-rex").exists()


def test_store_file_respects_an_explicit_persist_false(tmp_path):
    rules = PermissionRules({}, str(tmp_path), persist=False)
    rules.use_store_file(tmp_path / "rules.yaml")
    rules.add_allow_always("webfetch", {"url": "https://example.com/x"})
    assert not (tmp_path / "rules.yaml").exists()            # read only: nothing is written


def test_the_card_says_always_lasts_for_this_session():
    import json
    from pathlib import Path
    web = Path(__file__).resolve().parents[2] / "ai_runtime_rex" / "web"
    assert "session" in json.loads((web / "lang" / "en.json").read_text(encoding="utf-8"))["allowAlways"]
    assert "Allow for this session" == json.loads((web / "lang" / "en.json").read_text(encoding="utf-8"))["allowAlways"]
    assert "allowAlways" in (web / "static" / "cards.js").read_text(encoding="utf-8") or "t(\"allowAlways\")" in (web / "static" / "cards.js").read_text(encoding="utf-8")


def test_the_child_keeps_no_engine_history_file(child):
    """Review M-b: the engine's run history (every tool result, e.g. a `cat .env`) is not written by the web child;
    plain ai-rex is unchanged."""
    from ai_runtime_rex.core.session import create_session_manager
    ws, state, env, tmp = child
    assert env["AI_REX_SESSION__HISTORY_FILE"] == os.devnull
    manager = create_session_manager()
    manager.append("tool_call", {"tool": "bash", "args": {"command": "cat .env"},
                                 "result": {"stdout": "OPENAI_API_KEY=sk-live-0123456789abcdef"}})
    assert manager.history_file == __import__("pathlib").Path(os.devnull)
    leaked = [p for p in tmp.rglob("*") if p.is_file() and "sk-live" in p.read_text(encoding="utf-8", errors="ignore")]
    assert leaked == [] and not (state / "history.jsonl").exists()


def test_the_buffer_folder_stays_protected_without_a_state_dir(child, monkeypatch):
    """Recheck item 1: with no AI_REX_STATE_DIR the buffer file would live in <workspace>/.ai-rex/allow-buffer/;
    the memory-only buffer must still protect that folder (a session grant on a root write must not let an agent
    plant a buffer file the plain REPL loads later), and still write nothing there."""
    ws, _, _, _ = child
    monkeypatch.delenv("AI_REX_STATE_DIR", raising=False)
    monkeypatch.setattr(ab, "install_dir", lambda start=None: None)
    monkeypatch.setattr(config_mod, "_config", None)
    gate, asker = _gate("allow_always")
    planted = ab.buffer_file(str(ws), ab.state_dir(str(ws)))
    assert str(planted).startswith(str(ws))
    rel = os.path.relpath(planted, ws)
    for tool, args in (("fileops", {"operation": "write", "path": rel, "content": "{}"}),
                       ("edit", {"path": rel, "old": "a", "new": "b"})):
        decision = gate.check(tool, args)
        assert not decision.allowed and "allow buffer folder is protected" in decision.reason, (tool, decision)
    assert gate.check(*_read("src/pkg/a.py")).allowed                 # a session grant still works
    assert not (ws / ".ai-rex").exists()
