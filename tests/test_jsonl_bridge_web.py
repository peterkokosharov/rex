# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rex web glue in the JSONL bridge (design 2026-12-12-rex-web, G1 + G3).

G1: ``permission`` carries ``remember`` / ``remember_folder`` / ``detail_format``, and ``allow_always_folder``
reaches the gate (it used to become a deny). G3: ``tool_end`` carries ``name``, ``ms``, ``preview`` (<= 2000
characters) and ``diff`` when the result has one. R8: with an allow buffer, "Always for the folder" over the
bridge is remembered for later calls.
"""

from __future__ import annotations

import io
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from ai_runtime_rex.core.agent.gate import PermissionGate, PermissionRequest
from ai_runtime_rex.core.cli.jsonl_bridge import JsonlBridge, PREVIEW_CHARS
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.permissions import allow_buffer as ab
from ai_runtime_rex.core.tools.base import ToolResult

from tests.test_jsonl_bridge import FakeLoop, PipeStream, WaitOut, _config


class AskOnce(FakeLoop):
    """Asks one prepared question through the bridge asker."""

    def __init__(self, bridge, request: PermissionRequest) -> None:
        super().__init__(bridge)
        self.request = request
        self.answer = None

    def run(self, prompt: str) -> str:
        self.answer = self.bridge.asker.ask(self.request)
        return f"answer={self.answer}"


def _ask(request: PermissionRequest, decision):
    stream, out = PipeStream(), WaitOut()
    bridge = JsonlBridge(_config(), loop_factory=lambda b: AskOnce(b, request), stream=stream, out=out)
    thread = threading.Thread(target=bridge.run)
    thread.start()
    stream.feed({"type": "chat", "text": "go"})
    permission = out.wait_for("permission")
    stream.feed({"type": "permission_reply", "id": permission["id"], "decision": decision})
    out.wait_for("final")
    stream.feed({"type": "bye"})
    stream.close()
    thread.join(10)
    assert not thread.is_alive()
    return permission, bridge.loop.answer


DIFF = "--- a/x.txt\n+++ b/x.txt\n@@ -1 +1 @@\n-hello\n+hello world\n"


def _edit_request() -> PermissionRequest:
    return PermissionRequest(
        id="perm-1", tool="edit", kind="write", summary="edit x.txt", detail=DIFF,
        args={"path": "src/x.txt"}, remember="write src/x.txt", remember_folder="src", detail_format="diff",
    )


# ---------- G1 ----------

def test_permission_carries_the_buffer_fields_and_detail_format():
    permission, answer = _ask(_edit_request(), "allow_once")
    assert permission["remember"] == "write src/x.txt"
    assert permission["remember_folder"] == "src"
    assert permission["detail_format"] == "diff"
    assert answer == "allow_once"


def test_permission_without_buffer_has_empty_fields():
    request = PermissionRequest(id="perm-1", tool="bash", kind="exec", summary="run ls", detail="ls")
    permission, _ = _ask(request, "deny")
    assert permission["remember"] == "" and permission["remember_folder"] == ""
    assert permission["detail_format"] == "text"


def test_allow_always_folder_reaches_the_gate_not_deny():
    _, answer = _ask(_edit_request(), "allow_always_folder")
    assert answer == "allow_always_folder"


@pytest.mark.parametrize("decision", ["allow", "ALLOW_ONCE", "", None, 1, ["allow_once"], "allow_always_folder "])
def test_unknown_decisions_are_deny(decision):
    _, answer = _ask(_edit_request(), decision)
    assert answer == "deny"


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(ab, "_REGISTRY", {})
    monkeypatch.setenv(ab.ENV_STATE_DIR, str(tmp_path / "state"))
    monkeypatch.delenv(ab.ENV_SIZE, raising=False)
    w = tmp_path / "ws"
    (w / "src" / "pkg").mkdir(parents=True)
    (w / "src" / "pkg" / "a.py").write_text("x", encoding="utf-8")
    monkeypatch.chdir(w)
    return w


def _gate_over_bridge(ws, buffer_size):
    perms = {"defaults": {"read": "ask"}}
    if buffer_size is not None:
        perms["allow_buffer_size"] = buffer_size
    cfg = Config({"permissions": perms, "cli": {"unsafe_local_tools": True}})
    stream, out = PipeStream(), WaitOut()
    bridge = JsonlBridge(_config(), loop_factory=lambda b: FakeLoop(b), stream=stream, out=out)
    gate = PermissionGate.from_config(cfg, workspace=str(ws), persist=False)
    gate.set_asker(bridge.asker)
    return gate, bridge, out


def _check(gate, path, result):
    result["d"] = gate.check("fileops", {"operation": "read", "path": path})


def _ask_and_answer(gate, bridge, out, path, decision):
    result: dict = {}
    before = len([e for e in out.lines if e["type"] == "permission"])
    t = threading.Thread(target=_check, args=(gate, path, result))
    t.start()
    t.join(0.3)
    asked = [e for e in out.lines if e["type"] == "permission"][before:]
    if asked:
        bridge.asker.reply(asked[0]["id"], decision)
    t.join(5)
    assert not t.is_alive()
    return result["d"], (asked[0] if asked else None)


def test_r8_folder_answer_over_the_bridge_is_remembered(ws):
    gate, bridge, out = _gate_over_bridge(ws, 64)
    decision, permission = _ask_and_answer(gate, bridge, out, "src/pkg/a.py", "allow_always_folder")
    assert decision.allowed
    assert permission["remember_folder"] == "src/pkg"
    assert permission["remember"] == "read src/pkg/a.py"
    decision, permission = _ask_and_answer(gate, bridge, out, "src/pkg/b.py", "deny")
    assert decision.allowed and permission is None  # the folder answer covers it: no new question


def test_r8_without_a_buffer_no_folder_is_offered(ws):
    gate, bridge, out = _gate_over_bridge(ws, None)
    decision, permission = _ask_and_answer(gate, bridge, out, "src/pkg/a.py", "allow_always")
    assert decision.allowed
    assert permission["remember"] == "" and permission["remember_folder"] == ""
    decision, permission = _ask_and_answer(gate, bridge, out, "src/pkg/a.py", "deny")
    assert decision.allowed and permission is None  # exact allow rule, kept for the process


# ---------- G3 ----------

def _bridge():
    out = io.StringIO()
    bridge = JsonlBridge(_config(), loop_factory=lambda b: FakeLoop(b), stream=io.StringIO(""), out=out)
    return bridge, out


def _events(out):
    return [json.loads(line) for line in out.getvalue().splitlines()]


def test_tool_end_has_name_ms_and_preview(monkeypatch):
    clock = iter([10.0, 10.25])
    monkeypatch.setattr("ai_runtime_rex.core.cli.jsonl_bridge.time.monotonic", lambda: next(clock))
    bridge, out = _bridge()
    bridge.on_tool_start("fileops", {"operation": "read", "path": "x.txt", "_role": "r"})
    bridge.on_tool_end(ToolResult(tool_name="fileops", success=True, result="hello"))
    end = _events(out)[-1]
    assert end == {"type": "tool_end", "ok": True, "error": None, "name": "fileops", "ms": 250,
                   "preview": "hello"}


def test_tool_end_preview_is_capped_and_dicts_are_json():
    bridge, out = _bridge()
    bridge.on_tool_start("bash", {"command": "x"})
    bridge.on_tool_end(ToolResult(tool_name="bash", success=True, result={"stdout": "y" * 5000, "exit": 0}))
    end = _events(out)[-1]
    assert len(end["preview"]) == PREVIEW_CHARS == 2000
    assert end["preview"].startswith('{"stdout": "yyy')
    assert "diff" not in end


def test_tool_end_carries_the_edit_diff_outside_the_preview():
    bridge, out = _bridge()
    bridge.on_tool_start("edit", {"path": "x.txt"})
    bridge.on_tool_end(ToolResult(tool_name="edit", success=True,
                                  result={"ok": True, "path": "x.txt", "replacements": 1, "diff": DIFF}))
    end = _events(out)[-1]
    assert end["diff"] == DIFF
    assert "diff" not in json.loads(end["preview"])


def test_tool_end_for_an_error_and_without_a_start():
    bridge, out = _bridge()
    bridge.on_tool_end(ToolResult(tool_name="nosuch", success=False, error="Unknown tool: nosuch"))
    end = _events(out)[-1]
    assert end["ok"] is False and end["error"] == "Unknown tool: nosuch"
    assert end["name"] == "nosuch" and end["ms"] == 0 and end["preview"] == ""


def test_tool_end_with_unserialisable_result_and_plain_object():
    bridge, out = _bridge()
    bridge.on_tool_start("x", {})
    bridge.on_tool_end(SimpleNamespace(success=True, error=None, result={"o": object()}))
    end = _events(out)[-1]
    assert end["name"] == "x" and end["preview"].startswith('{"o": "<object object')


# ---------- R8: does --jsonl attach the allow buffer? ----------

def test_r8_jsonl_has_no_buffer_by_default_and_the_flag_turns_it_on(monkeypatch):
    """Protocol mode (``--jsonl``) is not env-only: without ``--allow-buffer`` / ``AI_REX_ALLOW_BUFFER`` / a config
    value the buffer is off, so no folder answer is offered and "always" becomes an exact allow rule (kept in the
    workspace store, ``permissions.persist`` defaults to on there). ``rex web`` passes ``--allow-buffer``."""
    from runtime.cli_args import create_parser
    from runtime.setup import KEY_ALLOW_BUFFER, apply_allow_buffer

    monkeypatch.delenv(ab.ENV_SIZE, raising=False)
    cfg = Config({})
    assert apply_allow_buffer(cfg, None, env_only=False) == "default (off)"
    assert cfg.get(KEY_ALLOW_BUFFER) is None
    args = create_parser().parse_args(["--jsonl", "--allow-buffer", "1024"])
    assert args.jsonl and apply_allow_buffer(cfg, args.allow_buffer, env_only=False) == "flag --allow-buffer"
    assert cfg.get(KEY_ALLOW_BUFFER) == 1024
