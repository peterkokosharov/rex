# SPDX-License-Identifier: MIT
"""Integration tests: native helpers wired into rex components."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.tools.fileops import FileOpsTool
from ai_runtime_rex.core.llm.client import LiteLLMClient


class TestFileOpsNative(unittest.TestCase):
    def setUp(self):
        self.cfg = Config({"cli": {"unsafe_local_tools": True}})
        self.tool = FileOpsTool(self.cfg)

    def test_grep_and_glob(self):
        # Local fileops are confined to the workspace (cwd), so run inside it.
        old_cwd = os.getcwd()
        self.addCleanup(os.chdir, old_cwd)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            os.chdir(root)
            (root / "a.txt").write_text("hello world\nbye\n", encoding="utf-8")
            (root / "sub").mkdir()
            (root / "sub" / "b.py").write_text("print('hello')\n", encoding="utf-8")

            g = self.tool.execute(operation="grep", pattern="hello", path=".")
            texts = [m["text"] for m in g["matches"]]
            self.assertTrue(any("hello world" in t for t in texts))
            self.assertTrue(any("print('hello')" in t for t in texts))

            gl = self.tool.execute(operation="glob", pattern="**/*.py", root=".")
            self.assertTrue(any(p.endswith("b.py") for p in gl["matches"]))
            os.chdir(old_cwd)


class TestSSEParseNative(unittest.TestCase):
    def setUp(self):
        self.client = LiteLLMClient("http://127.0.0.1:1", "dummy", "dummy")

    def test_parse(self):
        self.assertIsNone(self.client._parse_sse_line("event: ping"))
        self.assertEqual(self.client._parse_sse_line("data: [DONE]"), {"done": True})
        obj = self.client._parse_sse_line('data: {"id":"1","choices":[]}')
        self.assertEqual(obj["id"], "1")


if __name__ == "__main__":
    unittest.main()
