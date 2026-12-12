# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Sandbox auto bash: a pre_tool hook "allow" for bash is final only in a detected sandbox (docs/HOOKS.md)."""

from __future__ import annotations

import itertools
import os
import stat
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import runtimelib.agent.gate as gate_mod
from runtimelib.agent.gate import PermissionGate
from runtimelib.agent.sandbox_auto import detect_sandbox, guard_hooks_protected
from runtimelib.config import Config
from runtimelib.hooks.commands import CommandHookRunner, parse_hooks
from runtimelib.permissions.rules import PermissionRules


class Asker:
    def __init__(self, answer="deny"):
        self.answer, self.asked = answer, 0

    def ask(self, request):
        self.asked += 1
        return self.answer


def st(mode=stat.S_IFREG | 0o644, uid=0):
    return SimpleNamespace(st_mode=mode, st_uid=uid)


class Probe:
    """Fake system for detect_sandbox."""

    def __init__(self, files=None, mounts="", euid=1000, sudo=False, markers=None):
        self.files, self.mounts, self.euid, self.sudo, self.markers = files or {}, mounts, euid, sudo, markers or {}

    def lstat(self, path):
        if path in self.markers:
            return self.markers[path]
        raise OSError("no such file")

    def read(self, path):
        if path == "/proc/self/mounts":
            return self.mounts
        if path in self.files:
            return self.files[path]
        raise OSError("no such file")

    def detect(self, platform="linux"):
        return detect_sandbox(platform=platform, lstat=self.lstat, read_text=self.read, geteuid=lambda: self.euid,
                              sudo_nopasswd=lambda: self.sudo)


WSL = {"/proc/sys/kernel/osrelease": "5.15.153.1-microsoft-standard-WSL2\n"}
MNT = "C:\\134 /mnt/c 9p rw 0 0\ntmpfs /run tmpfs rw 0 0\nD: /mnt/d drvfs rw 0 0\n"


class DetectTests(unittest.TestCase):
    def test_docker_and_podman_markers_need_root_regular_file(self):
        for marker in ("/.dockerenv", "/run/.containerenv"):
            self.assertTrue(Probe(markers={marker: st()}).detect()[0], marker)

    def test_marker_not_root_owned_or_symlink_or_dir_is_ignored(self):
        for bad in (st(uid=1000), st(mode=stat.S_IFLNK | 0o777), st(mode=stat.S_IFDIR | 0o755)):
            self.assertFalse(Probe(markers={"/.dockerenv": bad}).detect()[0])

    def test_wsl_ok_when_interop_off_user_not_root(self):
        ok, why = Probe(files=dict(WSL)).detect()
        self.assertTrue(ok)
        self.assertIn("WSL", why)

    def test_wsl_interop_disabled_file_ok_enabled_not(self):
        off = dict(WSL, **{"/proc/sys/fs/binfmt_misc/WSLInterop": "disabled\n"})
        self.assertTrue(Probe(files=off).detect()[0])
        on = dict(WSL, **{"/proc/sys/fs/binfmt_misc/WSLInterop": "enabled\ninterpreter /init\nflags: PF\n"})
        ok, why = Probe(files=on).detect()
        self.assertFalse(ok)
        self.assertIn("interop", why.lower())
        late = dict(WSL, **{"/proc/sys/fs/binfmt_misc/WSLInterop-late": "enabled\n"})
        self.assertFalse(Probe(files=late).detect()[0])

    def test_wsl_root_or_passwordless_sudo_is_not_a_sandbox(self):
        self.assertFalse(Probe(files=dict(WSL), euid=0).detect()[0])
        ok, why = Probe(files=dict(WSL), sudo=True).detect()
        self.assertFalse(ok)
        self.assertIn("sudo", why)

    def test_wsl_names_windows_mount_roots(self):
        ok, why = Probe(files=dict(WSL), mounts=MNT).detect()
        self.assertTrue(ok)
        self.assertIn("guard must deny", why)
        self.assertIn("/mnt/c", why)
        self.assertIn("/mnt/d", why)
        self.assertNotIn("/run", why)

    def test_plain_linux_is_not_a_sandbox(self):
        ok, why = Probe(files={"/proc/sys/kernel/osrelease": "6.8.0-generic\n"}).detect()
        self.assertFalse(ok)
        self.assertTrue(why)

    def test_windows_and_macos_always_false(self):
        for platform in ("win32", "darwin"):
            p = Probe(files=dict(WSL), markers={"/.dockerenv": st()})
            self.assertFalse(p.detect(platform)[0])

    def test_environment_variables_cannot_turn_it_on(self):
        env = {"container": "docker", "WSL_DISTRO_NAME": "Ubuntu", "WSL_INTEROP": "/run/x", "REX_SANDBOX": "1",
               "AI_REX_SANDBOX": "1", "DOCKER_CONTAINER": "1", "KUBERNETES_SERVICE_HOST": "x"}
        with mock.patch.dict(os.environ, env):
            self.assertFalse(Probe(files={"/proc/sys/kernel/osrelease": "6.8.0-generic"}).detect()[0])

    def test_unreadable_osrelease_is_not_a_sandbox(self):
        class Boom(Probe):
            def read(self, path):
                raise PermissionError("denied")
        self.assertFalse(Boom().detect()[0])


class GuardHookTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ws = Path(self._tmp.name) / "ws"
        self.ws.mkdir()
        self.guard = Path(self._tmp.name) / "guard" / "check.py"
        self.guard.parent.mkdir()
        self.guard.write_text("pass", encoding="utf-8")

    def runner(self, command):
        return CommandHookRunner(pre_tool=parse_hooks([{"command": command}]), cwd=str(self.ws))

    def check(self, command, writable=lambda p: False):
        return guard_hooks_protected(self.runner(command), str(self.ws), writable=writable)

    def test_absolute_outside_unwritable_ok(self):
        self.assertTrue(self.check([sys.executable, str(self.guard)])[0])

    def test_script_in_workspace_refused(self):
        inside = self.ws / "guard.py"
        inside.write_text("pass", encoding="utf-8")
        ok, why = self.check([sys.executable, str(inside)])
        self.assertFalse(ok)
        self.assertIn("workspace", why)

    def test_relative_script_refused(self):
        (self.ws / "guard.py").write_text("pass", encoding="utf-8")
        ok, why = self.check([sys.executable, "guard.py"])
        self.assertFalse(ok)
        self.assertIn("relative", why)

    def test_writable_script_or_folder_refused(self):
        ok, why = self.check([sys.executable, str(self.guard)], writable=lambda p: p == str(self.guard))
        self.assertFalse(ok)
        self.assertIn("writable", why)
        ok, _ = self.check([sys.executable, str(self.guard)], writable=lambda p: p == str(self.guard.parent))
        self.assertFalse(ok)

    def test_flag_arguments_are_not_paths(self):
        self.assertTrue(self.check([sys.executable, str(self.guard), "--strict", "deny"])[0])


class GateBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def hook(self, decision, match="*"):
        path = self.dir / f"h_{decision}.py"
        path.write_text(textwrap.dedent(f"""
            import json, sys
            sys.stdin.read()
            print(json.dumps({{"decision": {decision!r}}}))
        """), encoding="utf-8")
        return [{"match": match, "command": [sys.executable, str(path)]}]

    def gate(self, *, flag=True, sandbox=True, hook="allow", asker=None, ask_rules=(), match="*", on_error="deny",
             protected=True, flag_value=True):
        perms = {"sandbox_auto_bash": flag_value} if flag else {}
        config = Config({"permissions": perms})
        rules = PermissionRules({"ask": list(ask_rules)}, str(self.dir), store_dir=self.dir / "store", persist=False)
        hooks = None
        if hook:
            hooks = CommandHookRunner(pre_tool=parse_hooks(self.hook(hook, match)), cwd=str(self.dir),
                                      mode="guard", on_error=on_error)
        with mock.patch.object(gate_mod, "detect_sandbox", return_value=(sandbox, "mocked")), \
                mock.patch.object(gate_mod, "guard_hooks_protected",
                                  return_value=(protected, "ok" if protected else "guard hook is writable")):
            return PermissionGate(rules, hooks, asker or Asker(), "guard", config=config)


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
                    self.assertEqual(asker.asked, 1)
                    self.assertFalse(d.allowed)

    def test_hook_deny_always_wins(self):
        asker = Asker("allow_once")
        d = self.gate(hook="deny", asker=asker).check("bash", {"command": "make"})
        self.assertFalse(d.allowed)
        self.assertEqual(d.source, "hook")
        self.assertEqual(asker.asked, 0)

    def test_hook_ask_still_asks_in_sandbox(self):
        asker = Asker("deny")
        self.gate(hook="ask", asker=asker).check("bash", {"command": "make"})
        self.assertEqual(asker.asked, 1)

    def test_non_bash_hook_allow_is_plain_hook(self):
        asker = Asker("deny")
        d = self.gate(flag=False, sandbox=False, asker=asker).check("webfetch", {"url": "https://example.com"})
        self.assertTrue(d.allowed)
        self.assertEqual(d.source, "hook")

    def test_flag_must_be_boolean_true(self):
        for value in ("true", "false", 1, "yes"):
            asker = Asker("deny")
            self.gate(flag_value=value, asker=asker).check("bash", {"command": "make"})
            self.assertEqual(asker.asked, 1, value)

    def test_deny_rule_beats_everything(self):
        asker = Asker("allow_once")
        gate = self.gate(asker=asker)
        gate.rules = PermissionRules({"deny": ["bash(rm *)"]}, str(self.dir), store_dir=self.dir / "store",
                                     persist=False)
        d = gate.check("bash", {"command": "rm -rf x"})
        self.assertFalse(d.allowed)
        self.assertEqual(d.source, "rule")


class H1Tests(GateBase):
    """Owner ask rules and rex's own "cannot be checked" asks are never overridden by the hook."""

    def test_explicit_ask_rule_keeps_asking(self):
        asker = Asker("deny")
        d = self.gate(asker=asker, ask_rules=["bash(make*)"]).check("bash", {"command": "make all"})
        self.assertEqual(asker.asked, 1)
        self.assertFalse(d.allowed)

    def test_dynamic_command_word_keeps_asking(self):
        asker = Asker("deny")
        d = self.gate(asker=asker).check("bash", {"command": "$(echo rm) -rf /mnt/c/x"})
        self.assertEqual(asker.asked, 1)
        self.assertFalse(d.allowed)

    def test_git_push_ask_rule_keeps_asking(self):
        asker = Asker("deny")
        self.gate(asker=asker, ask_rules=["bash(git push*)"]).check("bash", {"command": "git push origin x"})
        self.assertEqual(asker.asked, 1)

    def test_cd_into_host_mount_reaches_the_guard_which_can_deny(self):
        # rex has no rule for a plain cd + rm: the guard hook decides. An allowing hook lets it through
        # (the guard's job), a denying one stops it.
        cmd = "cd /mnt/c && rm -rf Users"
        asker = Asker("deny")
        self.assertTrue(self.gate(asker=asker).check("bash", {"command": cmd}).allowed)
        self.assertFalse(self.gate(hook="deny", asker=Asker("allow_once")).check("bash", {"command": cmd}).allowed)


class M1M3Tests(GateBase):
    def test_on_error_ignore_turns_it_off(self):
        asker = Asker("deny")
        gate = self.gate(on_error="ignore", asker=asker)
        gate.check("bash", {"command": "make"})
        self.assertEqual(asker.asked, 1)
        self.assertIn("on_error", gate.sandbox_auto_bash_status)
        self.assertIn("off", gate.sandbox_auto_bash_status)

    def test_hook_not_matching_bash_is_off(self):
        asker = Asker("deny")
        gate = self.gate(match="fileops", asker=asker)
        gate.check("bash", {"command": "make"})
        self.assertEqual(asker.asked, 1)
        self.assertIn("off", gate.sandbox_auto_bash_status)
        self.assertIn("bash", gate.sandbox_auto_bash_status)

    def test_status_on_only_when_everything_holds(self):
        self.assertIn("sandbox auto bash: on", self.gate().sandbox_auto_bash_status)

    def test_writable_guard_hook_turns_it_off(self):
        asker = Asker("deny")
        gate = self.gate(protected=False, asker=asker)
        gate.check("bash", {"command": "make"})
        self.assertEqual(asker.asked, 1)
        self.assertIn("writable", gate.sandbox_auto_bash_status)


class M2PinTests(GateBase):
    def test_detection_runs_once_at_start(self):
        with mock.patch.object(gate_mod, "detect_sandbox", return_value=(True, "mocked")) as det, \
                mock.patch.object(gate_mod, "guard_hooks_protected", return_value=(True, "ok")):
            config = Config({"permissions": {"sandbox_auto_bash": True}})
            rules = PermissionRules({}, str(self.dir), store_dir=self.dir / "store", persist=False)
            hooks = CommandHookRunner(pre_tool=parse_hooks(self.hook("allow")), cwd=str(self.dir))
            gate = PermissionGate(rules, hooks, Asker(), "guard", config=config)
            for _ in range(3):
                gate.check("bash", {"command": "make"})
            self.assertEqual(det.call_count, 1)

    def test_later_marker_does_not_flip_the_mode(self):
        gate = self.gate(sandbox=False, asker=Asker("deny"))
        with mock.patch.object(gate_mod, "detect_sandbox", return_value=(True, "marker appeared")):
            d = gate.check("bash", {"command": "make"})
        self.assertFalse(d.allowed)  # still asked (the asker denies)

    def test_mode_pin_turns_it_off(self):
        asker = Asker("deny")
        gate = self.gate(asker=asker)
        gate.mode = "guard"  # detaches the config
        gate.check("bash", {"command": "make"})
        self.assertEqual(asker.asked, 1)


class FlagSourceTests(unittest.TestCase):
    def test_flag_is_read_from_yaml_only(self):
        cfg = Config({"permissions": {"sandbox_auto_bash": True}})
        cfg._yaml_data = {}  # as Config.load builds it: the YAML file did not set the key
        self.assertIsNone(cfg.get_yaml("permissions.sandbox_auto_bash"))
        self.assertTrue(cfg.get("permissions.sandbox_auto_bash"))

    def test_config_load_keeps_yaml_snapshot_apart_from_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            yaml_path = Path(tmp) / "config.yaml"
            yaml_path.write_text("permissions:\n  sandbox_auto_bash: true\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"AI_REX_PERMISSIONS__SANDBOX_AUTO_BASH": "false"}):
                cfg = Config.load(config_path=yaml_path, env_path=Path(tmp) / "none.env")
            self.assertIs(cfg.get_yaml("permissions.sandbox_auto_bash"), True)

    def test_env_cannot_set_the_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            yaml_path = Path(tmp) / "config.yaml"
            yaml_path.write_text("hooks:\n  on_error: deny\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"AI_REX_PERMISSIONS__SANDBOX_AUTO_BASH": "true"}):
                cfg = Config.load(config_path=yaml_path, env_path=Path(tmp) / "none.env")
            self.assertIsNone(cfg.get_yaml("permissions.sandbox_auto_bash"))


class StatusLineTests(GateBase):
    def from_config(self, detect, protected=(True, "ok")):
        lines = []
        cfg = Config({"permissions": {"sandbox_auto_bash": True}, "hooks": {"pre_tool": self.hook("allow")}})
        with mock.patch.object(gate_mod, "detect_sandbox", return_value=detect), \
                mock.patch.object(gate_mod, "guard_hooks_protected", return_value=protected):
            gate = PermissionGate.from_config(cfg, workspace=str(self.dir), persist=False,
                                              notify=lambda sev, text: lines.append(text))
        return gate, lines

    def test_off_status(self):
        gate, lines = self.from_config((False, "no container marker"))
        self.assertEqual(len(lines), 1)
        self.assertIn("sandbox auto bash: off", lines[0])
        self.assertIn("no container marker", lines[0])

    def test_on_status_names_mount_roots(self):
        gate, lines = self.from_config((True, "WSL; guard must deny: /mnt/c"))
        self.assertIn("sandbox auto bash: on", lines[0])
        self.assertIn("guard must deny: /mnt/c", lines[0])

    def test_no_line_when_not_configured(self):
        lines = []
        PermissionGate.from_config(Config({}), workspace=str(self.dir), persist=False,
                                   notify=lambda sev, text: lines.append(text))
        self.assertEqual(lines, [])

    def test_hook_commands_become_protected_paths(self):
        gate, _ = self.from_config((False, "x"))
        self.assertTrue(any("h_allow.py" in p for p in gate.rules.extra_protected))


if __name__ == "__main__":
    unittest.main()
