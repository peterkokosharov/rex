# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Sandbox auto bash: a pre_tool hook "allow" for bash is final only in a detected sandbox (docs/HOOKS.md)."""

from __future__ import annotations

import itertools
import json
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import runtimelib.agent.gate as gate_mod
from runtimelib.agent.gate import PermissionGate, detect_sandbox
from runtimelib.config import Config
from runtimelib.hooks.commands import CommandHookRunner, parse_hooks
from runtimelib.permissions.rules import PermissionRules


class Asker:
    def __init__(self, answer="deny"):
        self.answer, self.asked = answer, 0

    def ask(self, request):
        self.asked += 1
        return self.answer


class DetectTests(unittest.TestCase):
    def probe(self, files=(), osrelease=None, platform="linux"):
        def exists(p):
            return p in files

        def read(p):
            if osrelease is None:
                raise OSError("no such file")
            return osrelease
        return detect_sandbox(platform=platform, exists=exists, read_text=read)

    def test_docker_marker(self):
        self.assertTrue(self.probe(files=("/.dockerenv",))[0])

    def test_podman_marker(self):
        self.assertTrue(self.probe(files=("/run/.containerenv",))[0])

    def test_wsl_osrelease(self):
        for text in ("5.15.153.1-microsoft-standard-WSL2\n", "4.4.0-19041-Microsoft"):
            self.assertTrue(self.probe(osrelease=text)[0], text)

    def test_plain_linux_is_not_a_sandbox(self):
        ok, why = self.probe(osrelease="6.8.0-generic\n")
        self.assertFalse(ok)
        self.assertTrue(why)

    def test_windows_and_macos_always_false(self):
        for platform in ("win32", "darwin"):
            self.assertFalse(self.probe(files=("/.dockerenv",), osrelease="microsoft", platform=platform)[0])

    def test_environment_variables_cannot_turn_it_on(self):
        env = {"container": "docker", "WSL_DISTRO_NAME": "Ubuntu", "WSL_INTEROP": "/run/x", "REX_SANDBOX": "1",
               "AI_REX_SANDBOX": "1", "DOCKER_CONTAINER": "1", "KUBERNETES_SERVICE_HOST": "x"}
        with mock.patch.dict(os.environ, env):
            self.assertFalse(self.probe(osrelease="6.8.0-generic")[0])


class GateBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def hook(self, decision):
        path = self.dir / f"h_{decision}.py"
        path.write_text(textwrap.dedent(f"""
            import json, sys
            sys.stdin.read()
            print(json.dumps({{"decision": {decision!r}}}))
        """), encoding="utf-8")
        return [{"command": [sys.executable, str(path)]}]

    def gate(self, *, flag, sandbox, hook, asker):
        perms = {"sandbox_auto_bash": True} if flag else {}
        config = Config({"permissions": perms})
        rules = PermissionRules({}, str(self.dir), store_dir=self.dir / "store", persist=False)
        hooks = CommandHookRunner(pre_tool=parse_hooks(self.hook(hook) if hook else []), cwd=str(self.dir),
                                  mode="guard") if hook else None
        gate = PermissionGate(rules, hooks, asker, "guard", config=config)
        patcher = mock.patch.object(gate_mod, "detect_sandbox", return_value=(sandbox, "mocked"))
        patcher.start()
        self.addCleanup(patcher.stop)
        return gate


class CombinationTests(GateBase):
    def test_all_combinations(self):
        for flag, sandbox, hook in itertools.product((False, True), (False, True), (None, "allow")):
            with self.subTest(flag=flag, sandbox=sandbox, hook=hook):
                asker = Asker("deny")
                gate = self.gate(flag=flag, sandbox=sandbox, hook=hook, asker=asker)
                d = gate.check("bash", {"command": "make"})
                if flag and sandbox and hook:
                    self.assertTrue(d.allowed)
                    self.assertEqual(d.source, "hook+sandbox")
                    self.assertEqual(asker.asked, 0)
                else:
                    self.assertEqual(asker.asked, 1)  # today's behaviour: ask
                    self.assertFalse(d.allowed)  # this asker says deny

    def test_hook_deny_always_wins(self):
        asker = Asker("allow_once")
        d = self.gate(flag=True, sandbox=True, hook="deny", asker=asker).check("bash", {"command": "make"})
        self.assertFalse(d.allowed)
        self.assertEqual(d.source, "hook")
        self.assertEqual(asker.asked, 0)

    def test_hook_ask_still_asks_in_sandbox(self):
        asker = Asker("deny")
        self.gate(flag=True, sandbox=True, hook="ask", asker=asker).check("bash", {"command": "make"})
        self.assertEqual(asker.asked, 1)

    def test_non_bash_hook_allow_is_plain_hook(self):
        asker = Asker("deny")
        d = self.gate(flag=False, sandbox=False, hook="allow", asker=asker).check(
            "webfetch", {"url": "https://example.com"})
        self.assertTrue(d.allowed)
        self.assertEqual(d.source, "hook")

    def test_flag_must_be_boolean_true(self):
        asker = Asker("deny")
        gate = self.gate(flag=False, sandbox=True, hook="allow", asker=asker)
        gate._config = Config({"permissions": {"sandbox_auto_bash": "false"}})
        gate.check("bash", {"command": "make"})
        self.assertEqual(asker.asked, 1)

    def test_deny_rule_beats_everything(self):
        asker = Asker("allow_once")
        gate = self.gate(flag=True, sandbox=True, hook="allow", asker=asker)
        gate.rules = PermissionRules({"deny": ["bash(rm *)"]}, str(self.dir), store_dir=self.dir / "store",
                                     persist=False)
        d = gate.check("bash", {"command": "rm -rf x"})
        self.assertFalse(d.allowed)
        self.assertEqual(d.source, "rule")


class StatusLineTests(GateBase):
    def test_from_config_reports_status_once(self):
        lines = []
        cfg = Config({"permissions": {"sandbox_auto_bash": True},
                      "hooks": {"pre_tool": self.hook("allow")}})
        with mock.patch.object(gate_mod, "detect_sandbox", return_value=(False, "no container marker")):
            gate = PermissionGate.from_config(cfg, workspace=str(self.dir), persist=False,
                                              notify=lambda sev, text: lines.append(text))
        self.assertEqual(len(lines), 1)
        self.assertIn("sandbox auto bash: off", lines[0])
        self.assertIn("no container marker", lines[0])
        self.assertIn("off", gate.sandbox_auto_bash_status)

    def test_status_on(self):
        lines = []
        cfg = Config({"permissions": {"sandbox_auto_bash": True},
                      "hooks": {"pre_tool": self.hook("allow")}})
        with mock.patch.object(gate_mod, "detect_sandbox", return_value=(True, "container marker /.dockerenv")):
            PermissionGate.from_config(cfg, workspace=str(self.dir), persist=False,
                                       notify=lambda sev, text: lines.append(text))
        self.assertIn("sandbox auto bash: on", lines[0])

    def test_no_line_when_not_configured(self):
        lines = []
        PermissionGate.from_config(Config({}), workspace=str(self.dir), persist=False,
                                   notify=lambda sev, text: lines.append(text))
        self.assertEqual(lines, [])


if __name__ == "__main__":
    unittest.main()
