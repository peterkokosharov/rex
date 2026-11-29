# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Gate A review, MVP gaps of the embedding API: ``Agent.list_models()``, the turn's token usage in the 'final'
event, and ``PermissionRequest.detail_format`` ("diff" | "text") with the 20 000-character detail cap."""
import pytest

from ai_runtime_rex.api import Agent
from ai_runtime_rex.core.agent.gate import MAX_DETAIL_CHARS, PermissionGate, PermissionRequest, detail_format
from ai_runtime_rex.runtime.embed import GatewayLLM


def _reply(text="ok", usage=None):
    last = {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
    if usage:
        last["usage"] = usage
    return [{"choices": [{"index": 0, "delta": {"content": text}}]}, last]


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(tmp_path / "home"))


def _agent(chat, **kw):
    return Agent(model="fake", llm_client=GatewayLLM(chat, "fake", context_window=100000),
                 config_overrides={"cli.unsafe_local_tools": True}, **kw)


# --- list_models --------------------------------------------------------------------------------------------

class _Lister(GatewayLLM):
    def list_models(self):
        return [{"id": "m-a", "object": "model"}, {"object": "model"}, {"id": "m-b"}]


def test_list_models_returns_the_ids_of_the_client():
    agent = Agent(model="fake", llm_client=_Lister(lambda b: iter(()), "fake"))
    assert agent.list_models() == ["m-a", "m-b"]


def test_list_models_without_a_lister_is_empty():
    assert _agent(lambda b: iter(())).list_models() == []


def test_list_models_raises_on_failure():
    class Broken(GatewayLLM):
        def list_models(self):
            raise RuntimeError("Failed to list models: 502")
    agent = Agent(model="fake", llm_client=Broken(lambda b: iter(()), "fake"))
    with pytest.raises(RuntimeError, match="502"):
        agent.list_models()


# --- usage in 'final' ---------------------------------------------------------------------------------------

def test_final_carries_the_turns_reported_usage():
    replies = [_reply("one", {"prompt_tokens": 120, "completion_tokens": 7}),
               _reply("two", {"prompt_tokens": 200, "completion_tokens": 3})]
    agent = _agent(lambda body: iter(replies.pop(0)))
    final = [e for e in agent.stream("q", events=True) if e.kind == "final"][0]
    assert final.data == {"input_tokens": 120, "output_tokens": 7, "estimated": False}
    final = [e for e in agent.stream("q2", events=True) if e.kind == "final"][0]
    assert final.data == {"input_tokens": 200, "output_tokens": 3, "estimated": False}  # per turn, not summed


def test_final_usage_is_estimated_without_backend_numbers():
    agent = _agent(lambda body: iter(_reply("hello there")))
    final = [e for e in agent.stream("q", events=True) if e.kind == "final"][0]
    assert final.data["estimated"] is True and final.data["input_tokens"] > 0 and final.data["output_tokens"] > 0


# --- detail_format ------------------------------------------------------------------------------------------

def test_detail_format_recognises_a_unified_diff_only():
    assert detail_format("--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b") == "diff"
    assert detail_format("--- old\nfoo\n+++ new\nbar") == "text"  # fileops old/new: no hunk
    assert detail_format("ls -la") == "text"
    assert PermissionRequest(id="1", tool="t", kind="k", summary="s").detail_format == "text"


class _Recorder:
    def __init__(self):
        self.requests = []

    def ask(self, request):
        self.requests.append(request)
        return "deny"


def _ask(tool_name, args, tool=None, workspace=None):
    asker = _Recorder()
    from ai_runtime_rex.core.config import Config
    local = Config({"cli": {"unsafe_local_tools": True}})  # local mode: writes and commands are asked
    gate = PermissionGate.from_config(local, asker=asker, persist=False, workspace=workspace)
    gate.check(tool_name, args, tool)
    return asker.requests[0]


def test_a_diff_preview_is_marked_diff_and_bash_is_text():
    from ai_runtime_rex.core.tools.edit import make_diff

    class DiffTool:  # describes its call with the edit tool's diff preview
        name = "edit"

        def describe(self, args):
            return "edit f.txt", make_diff("hello\n", "bye\n", "f.txt")
    req = _ask("edit", {"path": "f.txt"}, DiffTool())
    assert req.detail_format == "diff" and req.detail.startswith("--- a/f.txt")
    assert _ask("bash", {"command": "rm -rf build"}).detail_format == "text"


def test_long_detail_is_truncated_at_the_cap():
    req = _ask("bash", {"command": "x" * (MAX_DETAIL_CHARS + 50)})
    assert MAX_DETAIL_CHARS == 20000
    assert req.detail.endswith("\n... (truncated)") and len(req.detail) == MAX_DETAIL_CHARS + len("\n... (truncated)")


def test_real_edit_tool_preview_is_a_diff_and_allow_once_applies_it(tmp_path, monkeypatch):
    """End to end with the real EditTool: read first (the edit tool requires it), then edit a relative path."""
    from tests.test_stream_characterisation import Script, _call, _text
    monkeypatch.chdir(tmp_path)
    (tmp_path / "f.txt").write_text("hello\n", encoding="utf-8")

    class Allow:
        def __init__(self):
            self.requests = []

        def ask(self, request):
            self.requests.append(request)
            return "allow_once"
    asker = Allow()
    script = Script(_call("fileops", {"operation": "read", "path": "f.txt"}, "c1"),
                    _call("edit", {"path": "f.txt", "old_string": "hello", "new_string": "bye"}, "c2"),
                    _text("done"))
    agent = Agent(model="fake", llm_client=GatewayLLM(script, "fake", context_window=100000),
                  tools=["fileops", "edit"], asker=asker, config_overrides={"cli.unsafe_local_tools": True})
    events = list(agent.stream("x", events=True))
    perms = [e.data for e in events if e.kind == "permission" and e.data["tool"] == "edit"]
    assert len(perms) == 1 and perms[0]["detail_format"] == "diff"
    assert "-hello" in perms[0]["detail"] and "+bye" in perms[0]["detail"]
    assert [e.result.success for e in events if e.kind == "tool_end" and e.name == "edit"] == [True]
    assert (tmp_path / "f.txt").read_text(encoding="utf-8") == "bye\n"
