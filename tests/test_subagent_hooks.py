# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-6, claude-sonnet-5-6
"""Sub-agents of the Python API stay under the caller's command hooks and deny rules (0.5.1), and the ``REX`` facade
emits its events without a TypeError. Real loop, gate, hook process and tools; only the model is a fake."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from ai_runtime_rex.core.agent import loop as loopmod
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.hooks import HookEngine, HookEvent
from ai_runtime_rex.core.llm import ChatCompletionChunk
from ai_runtime_rex.extras import rex as rexmod
from ai_runtime_rex.extras.orchestrator import Orchestrator
from ai_runtime_rex.extras.orchestrator.orchestrator import AgentContext, SubagentHandle

ARGS = {"operation": "read", "path": "a.txt"}
LLM = {"base_url": "http://127.0.0.1:9", "api_key": "none", "model": "m"}


class FakeLLM:
    """Asks for one read of a.txt, then says done; keeps the tool results it was given."""

    model = "m"

    def __init__(self):
        self.results = []

    def context_window(self, model=None):
        return None

    def chat_completion(self, messages, **kwargs):
        self.results = [str(m.content) for m in messages if m.role == "tool"]
        delta = {"content": "done"} if self.results else {"tool_calls": [{
            "index": 0, "id": "c1", "type": "function",
            "function": {"name": "fileops", "arguments": json.dumps(ARGS)}}]}
        yield ChatCompletionChunk(id="1", model="m", created=0, choices=[
            {"delta": delta, "finish_reason": "stop" if self.results else "tool_calls"}])


@pytest.fixture
def space(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    (work / "a.txt").write_text("CONTENT-OF-A\n", encoding="utf-8")
    monkeypatch.chdir(work)
    return work


def deny_hook(folder: Path) -> tuple[dict, Path]:
    log, script = folder / "hook.jsonl", folder / "hook.py"
    script.write_text("import sys\nopen(%r, 'a').write(sys.stdin.read() + '\\n')\n"
                      "sys.stderr.write('HOOK-DENY')\nsys.exit(2)\n" % str(log), encoding="utf-8")
    return {"on_error": "deny", "pre_tool": [{"match": "*", "command": [sys.executable, "-I", str(script)]}]}, log


def run_subagent(config, work: Path):
    orch, llm = Orchestrator(config, project_root=work), FakeLLM()
    orch.history_file = work.parent / "history.jsonl"
    ctx = AgentContext(agent_id="reviewer-001", role="REVIEWER", worktree_path=str(work), session_id="s", depth=1,
                       allowed_tools=["fileops"], task="t")
    handle = SubagentHandle(agent_id=ctx.agent_id, context=ctx, _orchestrator=orch)
    with mock.patch.object(loopmod.LiteLLMClient, "from_config", return_value=llm):
        asyncio.run(orch._run_subagent(handle))
    return handle._result, llm.results


@pytest.mark.parametrize("wrap", [dict, Config])
def test_orchestrator_subagent_calls_the_pre_tool_hook(space, wrap):
    hooks, log = deny_hook(space.parent)
    result, seen = run_subagent(wrap({"liteLLM": LLM, "hooks": hooks}), space)
    assert result.success and len(seen) == 1
    assert "HOOK-DENY" in seen[0] and "CONTENT-OF-A" not in seen[0]
    call, = [json.loads(ln) for ln in log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert (call["tool"], call["agent_id"], call["role"]) == ("fileops", "reviewer-001", "REVIEWER")


def test_orchestrator_subagent_keeps_the_deny_rules(space):
    _, seen = run_subagent({"liteLLM": LLM, "permissions": {"deny": ["fileops(read:a.txt)"]}}, space)
    assert len(seen) == 1 and "CONTENT-OF-A" not in seen[0] and "denied" in seen[0].lower()


def test_subagent_config_passes_restrictions_only(tmp_path):
    perms = {"allow": ["fileops(write)"], "ask": ["git"], "deny": ["webfetch"], "mode": "sandbox"}
    orch = Orchestrator({"liteLLM": LLM, "permissions": perms, "cli": {"unsafe_local_tools": True}}, tmp_path)
    ctx = AgentContext(agent_id="a", role="CODER", worktree_path=str(tmp_path), session_id="s", model="x")
    got = orch._build_runtime_config(ctx)
    assert got == {"liteLLM": dict(LLM, model="x"), "hooks": {}, "docker_guard": {},
                   "permissions": {"ask": ["git"], "deny": ["webfetch"], "mode": "sandbox", "defaults": {}}}


def make_rex(run):
    events = []
    engine = HookEngine()
    engine.subscribe([HookEvent.AGENT_END, HookEvent.AGENT_ERROR, HookEvent.SUBAGENT_SPAWN], events.append)
    sandbox = SimpleNamespace(create_worktree=lambda aid: SimpleNamespace(path=Path("."), branch="b", agent_id=aid))
    rex = rexmod.REX(Config({"liteLLM": LLM}), session_manager=SimpleNamespace(session_id="s"),
                     sandbox_manager=sandbox, hook_engine=engine)
    return rex, events, mock.patch.object(rexmod, "create_agent_loop", lambda *a, **k: SimpleNamespace(run=run))


def test_rex_run_agent_emits_its_end_and_error_events():
    def boom(task):
        raise RuntimeError("boom")

    for run, event, meta in ((lambda task: "ok", HookEvent.AGENT_END, {"output": "ok"}),
                             (boom, HookEvent.AGENT_ERROR, {"error": "boom"})):
        rex, events, patched = make_rex(run)
        with patched:
            result = asyncio.run(rex.run_agent("t", rexmod.AgentRole(name="CODER"), ["fileops"], None))
        assert result.success is (event is HookEvent.AGENT_END)
        assert [(e.event, e.metadata) for e in events] == [(event, meta)]


def test_rex_spawn_subagent_emits_the_spawn_event():
    rex, events, patched = make_rex(lambda task: "ok")
    parent = rexmod.AgentContext("p", rexmod.AgentRole(name="CODER"), None, "s")

    async def go():
        handle = await rex.spawn_subagent(parent, "t", rexmod.AgentRole(name="TESTER"), ["fileops"], None)
        return handle, await handle.wait()

    with patched:
        handle, result = asyncio.run(go())
    assert result.success
    spawn, = [e for e in events if e.event is HookEvent.SUBAGENT_SPAWN]
    assert spawn.agent_id == "p" and spawn.role == "TESTER" and spawn.metadata == {"child_id": handle.agent_id}


GUARDED = {"liteLLM": LLM, "permissions": {"mode": "sandbox", "allow": ["git"],
                                           "defaults": {"read": "ask", "sandbox": "allow"}},
           "docker_guard": {"engine": "podman", "read_only": ["core/hooks"], "network": False}}


@pytest.fixture
def fresh_guard(monkeypatch):
    import rex_tools.guard as guard
    monkeypatch.setattr(guard, "_guard_client", None)
    return guard


def sub_config(tmp_path, caller) -> Config:
    ctx = AgentContext(agent_id="a", role="CODER", worktree_path=str(tmp_path), session_id="s", model="x")
    return Config(Orchestrator(caller, tmp_path)._build_runtime_config(ctx))


def test_subagent_keeps_the_guard_settings_and_the_mode(tmp_path, fresh_guard):
    config = sub_config(tmp_path, GUARDED)
    assert config.get("permissions.mode") == "sandbox"
    assert config.get("permissions.defaults") == {"read": "ask"} and config.get("permissions.allow") is None
    client = fresh_guard.get_guard_client(config)  # the sub-agent is the first to need the guard
    assert client.engine == "podman" and client.copy.read_only == ("core/hooks",)


@pytest.mark.parametrize("stricter", [
    {"read_only": ["core/hooks"]}, {"engine": "podman"}, {"network": False}, {"allowed_domains": "example.org"},
])
def test_a_guard_started_with_weaker_settings_is_refused(fresh_guard, stricter):
    fresh_guard.get_guard_client(Config({"docker_guard": {"network": True}}))
    with pytest.raises(RuntimeError, match="weaker"):
        fresh_guard.get_guard_client(Config({"docker_guard": stricter}))


def test_an_exception_of_the_first_configuration_cannot_open_a_protected_file(fresh_guard):
    first = {"read_only": ["tools"], "read_only_except": ["tools/kb.py"]}
    fresh_guard.get_guard_client(Config({"docker_guard": first}))
    with pytest.raises(RuntimeError, match="weaker"):
        fresh_guard.get_guard_client(Config({"docker_guard": {"read_only": ["tools"]}}))


def test_the_same_or_a_weaker_configuration_shares_the_running_guard(fresh_guard):
    first = fresh_guard.get_guard_client(Config({"docker_guard": {"engine": "podman", "read_only": ["core"]}}))
    for section in ({}, {"read_only": ["Core/Hooks"]}, {"engine": "podman", "network": True}):
        assert fresh_guard.get_guard_client(Config({"docker_guard": section})) is first
    assert fresh_guard.get_guard_client() is first
