# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""The hook payload carries who is calling: host, agent_id, role, session_id, cwd (docs/HOOKS.md)."""

from __future__ import annotations

import json
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from ai_runtime_rex.core.agent.gate import PermissionGate
from ai_runtime_rex.core.agent.loop import AgentLoop
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.hooks.commands import CommandHookRunner, parse_hooks
from ai_runtime_rex.core.llm import ToolCall
from ai_runtime_rex.core.permissions.rules import PermissionRules
from ai_runtime_rex.core.tools.base import Tool, ToolSchema

CFG = {"liteLLM": {"base_url": "http://x", "api_key": "k", "model": "m"}}


class _Session:
    session_id = "sess-1"

    def append(self, *a, **k):
        pass


class _Tool(Tool):
    def __init__(self):
        super().__init__("fileops", "fake", ToolSchema("fileops", "fake", {"type": "object", "properties": {}}))
        self.calls = []

    def execute(self, **kw):
        self.calls.append(kw)
        return {"ok": True}


class HookCtxBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.dump = self.dir / "payloads.jsonl"
        body = f"""
            import json, sys
            data = sys.stdin.read()
            with open({str(self.dump)!r}, 'a', encoding='utf-8') as f:
                f.write(data.replace(chr(10), ' ') + chr(10))
        """
        path = self.dir / "dump.py"
        path.write_text(textwrap.dedent(body), encoding="utf-8")
        self.cmd = [sys.executable, str(path)]

    def payloads(self) -> list[dict]:
        return [json.loads(x) for x in self.dump.read_text(encoding="utf-8").splitlines()]

    def loop(self, **kw) -> AgentLoop:
        rules = PermissionRules({}, str(self.dir), store_dir=self.dir / "store", persist=False)
        hooks = CommandHookRunner(
            pre_tool=parse_hooks([{"command": self.cmd}]), post_tool=parse_hooks([{"command": self.cmd}]),
            cwd=str(self.dir), mode="guard")
        gate = PermissionGate(rules, hooks, None, "guard")
        return AgentLoop(Config(dict(CFG)), llm_client=object(), tools=[_Tool()], gate=gate,
                         session_manager=_Session(), **kw)

    def call(self, loop: AgentLoop, **extra) -> None:
        tc = ToolCall(id="c1", type="function", function={
            "name": "fileops", "arguments": json.dumps({"operation": "read", "path": "a.txt", **extra})})
        loop._execute_tool_calls([tc])


class CallerContextTests(HookCtxBase):
    def test_top_level_call(self):
        self.call(self.loop())
        pre, post = self.payloads()
        for p, event in ((pre, "pre_tool"), (post, "post_tool")):
            self.assertEqual(p["event"], event)
            self.assertEqual(p["host"], "rex")
            self.assertIsNone(p["agent_id"])
            self.assertIsNone(p["role"])
            self.assertEqual(p["session_id"], "sess-1")
            self.assertEqual(p["cwd"], str(self.dir))

    def test_subagent_call(self):
        self.call(self.loop(agent_id="reviewer-ab12", role="REVIEWER", depth=1))
        pre, post = self.payloads()
        for p in (pre, post):
            self.assertEqual(p["host"], "rex")
            self.assertEqual(p["agent_id"], "reviewer-ab12")
            self.assertEqual(p["role"], "REVIEWER")
            self.assertEqual(p["session_id"], "sess-1")

    def test_existing_fields_unchanged(self):
        self.call(self.loop())
        pre, post = self.payloads()
        self.assertEqual(pre["tool"], "fileops")
        self.assertEqual(pre["args"], {"operation": "read", "path": "a.txt"})  # no _role / _agent_id leak
        self.assertEqual(pre["session"], None)
        self.assertEqual(pre["mode"], "guard")
        self.assertTrue(post["ok"])
        self.assertIn("result_preview", post)

    def test_model_cannot_spoof_role_or_agent_id(self):
        self.call(self.loop(), _role="ADMIN", _agent_id="root-0")
        for p in self.payloads():
            self.assertIsNone(p["agent_id"])
            self.assertIsNone(p["role"])
            self.assertNotIn("_role", p.get("args", {}))
            self.assertNotIn("_agent_id", p.get("args", {}))

    def test_agent_with_identity_at_depth_zero_is_reported(self):
        # Rex.run_agent passes agent_id and role without a depth.
        self.call(self.loop(agent_id="coder-1a2b3c4d", role="CODER"))
        pre, _post = self.payloads()
        self.assertEqual(pre["agent_id"], "coder-1a2b3c4d")
        self.assertEqual(pre["role"], "CODER")

    def test_runner_without_caller_sends_nulls(self):
        runner = CommandHookRunner(pre_tool=parse_hooks([{"command": self.cmd}]), cwd=str(self.dir))
        runner.run_pre("bash", {"command": "ls"})
        p = self.payloads()[0]
        self.assertEqual((p["host"], p["agent_id"], p["role"]), ("rex", None, None))


class OldHookTests(HookCtxBase):
    def test_old_hook_ignoring_new_fields_still_works(self):
        old = self.dir / "old.py"
        old.write_text(textwrap.dedent("""
            import json, sys
            p = json.load(sys.stdin)
            if p['tool'] == 'bash':
                sys.stderr.write('no bash')
                sys.exit(2)
        """), encoding="utf-8")
        runner = CommandHookRunner(pre_tool=parse_hooks([{"command": [sys.executable, str(old)]}]), cwd=str(self.dir))
        caller = {"agent_id": "x-1", "role": "CODER", "session_id": "s"}
        self.assertIsNone(runner.run_pre("fileops", {}, caller=caller).decision)
        self.assertEqual(runner.run_pre("bash", {}, caller=caller).decision, "deny")


class OldGateTests(HookCtxBase):
    def test_custom_gate_without_caller_parameter_still_works(self):
        class OldGate:
            def check(self, name, args, tool=None):
                from ai_runtime_rex.core.agent.gate import GateDecision
                return GateDecision(True)

            def post(self, name, args, ok, error=None, result=None):
                return ""

        tool = _Tool()
        loop = AgentLoop(Config(dict(CFG)), llm_client=object(), tools=[tool], gate=OldGate(),
                         session_manager=_Session())
        self.call(loop)
        self.assertEqual(len(tool.calls), 1)


if __name__ == "__main__":
    unittest.main()
