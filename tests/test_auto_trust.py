# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""The one trust rule of sandbox auto bash (docs/HOOKS.md): the hook argv has one of two shapes and every file the
decision depends on is owned by root and not group/other-writable, with all its parent folders. Fake stat and
realpath, so these tests run on Windows too."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import ai_runtime_rex.core.agent.gate as gate_mod
from ai_runtime_rex.core.agent.gate import PermissionGate
from ai_runtime_rex.core.agent.sandbox_auto import (MINIMAL_ENV, bad_environment, parse_guard_argv, rex_code_paths, trust_guard,
                                           trusted_chain)
from ai_runtime_rex.core.config import Config, sysconfig
from ai_runtime_rex.core.hooks.commands import CommandHookRunner, HookCommand, parse_hooks
from ai_runtime_rex.core.permissions.rules import PermissionRules

PY = "/usr/bin/python3"
SCRIPT = "/opt/guard/check.py"
EXE = "/opt/guard/guard"


class FakeFs:
    """posix paths -> (uid, mode); folders default to root 0o755, files to root 0o644."""

    def __init__(self, overrides=None, missing=()):
        self.overrides, self.missing = overrides or {}, set(missing)

    def stat(self, path):
        if path in self.missing:
            raise OSError("missing")
        if path in self.overrides:
            uid, mode = self.overrides[path]
        else:
            uid, mode = 0, 0o755
        return SimpleNamespace(st_uid=uid, st_mode=stat.S_IFDIR | mode if path.count("/") < 3 else mode)

    @staticmethod
    def realpath(path):
        return path


def fs(**kw):
    return FakeFs(**kw)


class ArgvShapeTests(unittest.TestCase):
    def parse(self, argv):
        return parse_guard_argv(tuple(argv), realpath=FakeFs.realpath)

    def test_two_allowed_shapes(self):
        ok, why = self.parse([EXE])
        self.assertIsNotNone(ok, why)
        ok, why = self.parse([EXE, "--mode=strict", "--verbose"])
        self.assertIsNotNone(ok, why)
        ok, why = self.parse([PY, "-I", SCRIPT])
        self.assertEqual(ok, (PY, "-I", SCRIPT), why)
        ok, why = self.parse([PY, "-I", SCRIPT, "--mode=strict"])
        self.assertEqual(ok, (PY, "-I", SCRIPT, "--mode=strict"), why)

    def test_g1_attached_inline_and_module_forms_refused(self):
        for argv in ([PY, "-mguard"], [PY, "-Imguard"], [PY, "-cimport guard"], [PY, "-I", "-mguard"],
                     ["/usr/bin/node", "--eval=1"], [PY, "-m", "guard"], [PY, "-c", "x"], [PY, "-Ic", "x"]):
            self.assertIsNone(self.parse(argv)[0], argv)

    def test_g2_bare_program_name_refused(self):
        for argv in (["python3", "-I", SCRIPT], ["guard"], ["./guard"], [PY, "-I", "check.py"]):
            self.assertIsNone(self.parse(argv)[0], argv)

    def test_g4_python_must_be_isolated(self):
        self.assertIsNone(self.parse([PY, SCRIPT])[0])
        self.assertIsNone(self.parse([PY, "-s", SCRIPT])[0])
        self.assertIsNone(self.parse([PY, "-I", "-S", SCRIPT])[0])
        self.assertIsNone(self.parse([PY, "-I"])[0])

    def test_other_interpreters_refused(self):
        for exe in ("/usr/bin/node", "/usr/bin/perl", "/bin/sh", "/bin/bash", "/usr/bin/env", "/usr/bin/ruby",
                    "/usr/bin/php", "/usr/bin/java"):
            self.assertIsNone(self.parse([exe, SCRIPT])[0], exe)
            self.assertIsNone(self.parse([exe, "-I", SCRIPT])[0], exe)

    def test_only_long_options_after_the_program_or_script(self):
        self.assertIsNone(self.parse([EXE, "deny"])[0])
        self.assertIsNone(self.parse([EXE, "-v"])[0])
        self.assertIsNone(self.parse([PY, "-I", SCRIPT, "-x"])[0])
        self.assertIsNone(self.parse([PY, "-I", SCRIPT, "word"])[0])

    def test_symlinked_program_is_resolved_once(self):
        resolved = {"/usr/bin/python3": "/usr/bin/python3.12", "/opt/g/check": SCRIPT}
        ok, why = parse_guard_argv((PY, "-I", "/opt/g/check"), realpath=lambda p: resolved.get(p, p))
        self.assertEqual(ok, ("/usr/bin/python3.12", "-I", SCRIPT), why)

    def test_symlink_to_an_interpreter_is_still_an_interpreter(self):
        ok, _ = parse_guard_argv(("/opt/guard/guard",), realpath=lambda p: "/usr/bin/node" if p == EXE else p)
        self.assertIsNone(ok)


class TrustChainTests(unittest.TestCase):
    def chain(self, path, **kw):
        fake = fs(**kw)
        return trusted_chain(path, stat_fn=fake.stat, geteuid=lambda: 1000)

    def test_positive_case_root_owned_all_the_way(self):
        self.assertEqual(self.chain(SCRIPT), "")

    def test_g3_user_owned_file_refused_even_when_read_only(self):
        why = self.chain(SCRIPT, overrides={SCRIPT: (1000, 0o444)})
        self.assertIn(SCRIPT, why)
        self.assertIn("uid 1000", why)

    def test_g3_user_owned_parent_refused_rename_route(self):
        why = self.chain(SCRIPT, overrides={"/opt/guard": (1000, 0o555)})
        self.assertIn("/opt/guard", why)

    def test_g3_group_or_other_writable_refused_at_any_level(self):
        for target, mode in ((SCRIPT, 0o664), ("/opt/guard", 0o775), ("/opt", 0o757), ("/", 0o777)):
            why = self.chain(SCRIPT, overrides={target: (0, mode)})
            self.assertIn(target, why, target)
            self.assertIn("writable", why)

    def test_missing_path_refused(self):
        self.assertIn("cannot", self.chain(SCRIPT, missing=[SCRIPT]))

    def test_root_user_cannot_trust_root_owned_files(self):
        fake = fs()
        why = trusted_chain(SCRIPT, stat_fn=fake.stat, geteuid=lambda: 0)
        self.assertIn("root", why)


class TrustGuardTests(unittest.TestCase):
    def hooks(self, *commands):
        return CommandHookRunner(pre_tool=parse_hooks([{"command": list(c)} for c in commands]), cwd="/ws")

    def run_trust(self, hooks, sources=("/etc/ai-rex/config.yaml",), fake=None, euid=1000):
        fake = fake or fs()
        return trust_guard(hooks, sources, stat_fn=fake.stat, realpath=FakeFs.realpath, geteuid=lambda: euid)

    def test_positive_case_returns_resolved_commands(self):
        ok, why, commands = self.run_trust(self.hooks([PY, "-I", SCRIPT]))
        self.assertTrue(ok, why)
        self.assertEqual(commands, [(PY, "-I", SCRIPT)])

    def test_every_dependency_is_checked_with_exact_path_in_the_reason(self):
        for path in (PY, SCRIPT, "/etc/ai-rex/config.yaml", "/etc/ai-rex/.env"):
            fake = fs(overrides={path: (1000, 0o644)})
            ok, why, _ = self.run_trust(self.hooks([PY, "-I", SCRIPT]),
                                        sources=("/etc/ai-rex/config.yaml", "/etc/ai-rex/.env"), fake=fake)
            self.assertFalse(ok, path)
            self.assertIn(path, why)

    def test_g5_config_file_actually_used_is_checked(self):
        # an ACP --config path under the user's home: not root-owned
        fake = fs(overrides={"/home/u/my.yaml": (1000, 0o644), "/home/u": (1000, 0o755), "/home": (0, 0o755)})
        ok, why, _ = self.run_trust(self.hooks([EXE]), sources=("/home/u/my.yaml",), fake=fake)
        self.assertFalse(ok)
        self.assertIn("/home/u/my.yaml", why)

    def test_no_config_file_in_use_means_off(self):
        ok, why, _ = self.run_trust(self.hooks([EXE]), sources=())
        self.assertFalse(ok)
        self.assertIn("config", why)

    def test_bad_shape_in_any_hook_refuses_all(self):
        ok, why, _ = self.run_trust(self.hooks([PY, "-I", SCRIPT], [PY, "-mguard"]))
        self.assertFalse(ok)

    def test_rex_as_root_refused(self):
        ok, why, _ = self.run_trust(self.hooks([EXE]), euid=0)
        self.assertFalse(ok)
        self.assertIn("root", why)


class T1EnvTests(unittest.TestCase):
    def test_dangerous_variables_are_named(self):
        for name in ("LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP",
                     "PYTHONUSERBASE", "BASH_ENV", "ENV"):
            self.assertEqual(bad_environment({name: "x", "PATH": "/usr/bin"}), name)

    def test_clean_environment_is_fine(self):
        self.assertIsNone(bad_environment({"PATH": "/usr/bin", "HOME": "/home/u", "LANG": "C.UTF-8"}))

    def test_minimal_env_has_only_the_fixed_variables(self):
        self.assertEqual(set(MINIMAL_ENV), {"PATH", "LANG", "LC_ALL", "HOME"})
        self.assertEqual(MINIMAL_ENV["PATH"], "/usr/sbin:/usr/bin:/sbin:/bin")
        self.assertEqual(MINIMAL_ENV["HOME"], "/")

    def test_pre_hook_process_gets_exactly_the_minimal_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "env.txt"
            script = Path(tmp) / "env.py"
            script.write_text("import os, sys, json\nsys.stdin.read()\nopen(%r, 'w').write(json.dumps(sorted(os.environ)))\n"
                              % str(out), encoding="utf-8")
            runner = CommandHookRunner(pre_tool=parse_hooks([{"command": [sys.executable, str(script)]}]), cwd=tmp)
            runner.pre_env = {**MINIMAL_ENV, **{k: v for k, v in os.environ.items()
                                                if k in ("SYSTEMROOT", "SYSTEMDRIVE")}}  # Windows python needs it
            with mock.patch.dict(os.environ, {"LD_PRELOAD": "/tmp/x.so", "BASH_ENV": "/tmp/x.sh"}):
                runner.run_pre("bash", {"command": "ls"})
            import json
            seen = set(json.loads(out.read_text(encoding="utf-8")))
        self.assertNotIn("LD_PRELOAD", seen)
        self.assertNotIn("BASH_ENV", seen)
        self.assertTrue(seen <= set(MINIMAL_ENV) | {"SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "WINDIR"} | {"__PYVENV_LAUNCHER__", "__CF_USER_TEXT_ENCODING"}, seen)  # macOS adds the last one to every process


class T2CodeTests(unittest.TestCase):
    def hooks(self):
        return CommandHookRunner(pre_tool=parse_hooks([{"command": [EXE]}]), cwd="/ws")

    def test_rex_code_paths_name_package_python_and_user_site(self):
        found = rex_code_paths(user_site="/home/u/.local/lib/python3.12/site-packages", user_site_exists=lambda p: True,
                               no_user_site=False)
        self.assertIn(os.path.realpath(sys.executable), found)
        import ai_runtime_rex
        self.assertIn(os.path.dirname(os.path.realpath(ai_runtime_rex.__file__)), found)
        self.assertIn("/home/u/.local/lib/python3.12/site-packages", found)

    def test_user_site_skipped_when_absent_or_disabled(self):
        a = rex_code_paths(user_site="/u/site", user_site_exists=lambda p: False, no_user_site=False)
        b = rex_code_paths(user_site="/u/site", user_site_exists=lambda p: True, no_user_site=True)
        self.assertNotIn("/u/site", a)
        self.assertNotIn("/u/site", b)

    def test_each_code_path_is_chain_checked_and_named(self):
        for target in ("/home/u/rex/ai_runtime_rex", "/usr/bin/python3.12", "/home/u/.local/site"):
            fake = fs(overrides={target: (1000, 0o755)})
            ok, why, _ = trust_guard(self.hooks(), ("/etc/ai-rex/config.yaml",), stat_fn=fake.stat,
                                     realpath=FakeFs.realpath, geteuid=lambda: 1000,
                                     extra=("/home/u/rex/ai_runtime_rex", "/usr/bin/python3.12", "/home/u/.local/site"))
            self.assertFalse(ok, target)
            self.assertIn(target, why)


class T3OptionValueTests(unittest.TestCase):
    def run_trust(self, argv, fake=None):
        hooks = CommandHookRunner(pre_tool=parse_hooks([{"command": argv}]), cwd="/ws")
        fake = fake or fs()
        return trust_guard(hooks, ("/etc/ai-rex/config.yaml",), stat_fn=fake.stat, realpath=FakeFs.realpath,
                           geteuid=lambda: 1000)

    def test_path_valued_option_is_chain_checked(self):
        ok, why, _ = self.run_trust([PY, "-I", SCRIPT, "--policy=/opt/guard/p.yaml"])
        self.assertTrue(ok, why)
        fake = fs(overrides={"/opt/guard/p.yaml": (1000, 0o644)})
        ok, why, _ = self.run_trust([PY, "-I", SCRIPT, "--policy=/opt/guard/p.yaml"], fake)
        self.assertFalse(ok)
        self.assertIn("/opt/guard/p.yaml", why)

    def test_home_or_relative_path_values_refused(self):
        for value in ("--policy=~/p.yaml", "--policy=rules/p.yaml", "--policy=../p.yaml"):
            ok, why, _ = self.run_trust([PY, "-I", SCRIPT, value])
            self.assertFalse(ok, value)

    def test_plain_values_are_fine(self):
        self.assertTrue(self.run_trust([PY, "-I", SCRIPT, "--mode=strict", "--verbose"])[0])


class GatePinTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def build(self, trust, hooks_yaml=None, data_hooks=None, bad=None):
        data = {"permissions": {"sandbox_auto_bash": True},
                "hooks": data_hooks or {"on_error": "deny", "pre_tool": [{"command": [EXE]}]}}
        yaml = data if hooks_yaml is None else hooks_yaml
        cfg = Config(data, yaml)
        rules = PermissionRules({}, str(self.dir), store_dir=self.dir / "store", persist=False)
        hooks = CommandHookRunner.from_config(data["hooks"], cwd=str(self.dir))
        with mock.patch.object(gate_mod, "detect_sandbox", return_value=(True, "mocked")), \
                mock.patch.object(gate_mod, "bad_environment", return_value=bad), \
                mock.patch.object(gate_mod, "trust_guard", return_value=trust):
            return PermissionGate(rules, hooks, None, "guard", config=cfg)

    def test_g2_gate_runs_exactly_the_resolved_paths(self):
        resolved = [("/usr/bin/python3.12", "-I", "/opt/guard/check.py")]
        gate = self.build((True, "ok", resolved))
        self.assertTrue(gate.sandbox_auto_bash_status.startswith("sandbox auto bash: on"))
        self.assertEqual([h.command for h in gate.hooks.pre_tool], resolved)

    def test_hooks_from_the_environment_turn_it_off(self):
        gate = self.build((True, "ok", None), hooks_yaml={"permissions": {"sandbox_auto_bash": True}})
        self.assertIn("off", gate.sandbox_auto_bash_status)
        self.assertIn("environment", gate.sandbox_auto_bash_status)

    def test_t1_dangerous_rex_environment_turns_it_off_with_reason(self):
        gate = self.build((True, "ok", None), bad="LD_PRELOAD")
        self.assertIn("off", gate.sandbox_auto_bash_status)
        self.assertIn("LD_PRELOAD", gate.sandbox_auto_bash_status)

    def test_t1_auto_mode_gives_pre_hooks_the_minimal_env(self):
        gate = self.build((True, "ok", None))
        self.assertEqual(gate.hooks.pre_env, MINIMAL_ENV)

    def test_t2_gate_passes_rex_code_paths_to_the_rule(self):
        with mock.patch.object(gate_mod, "trust_guard", return_value=(True, "ok", None)) as rule, \
                mock.patch.object(gate_mod, "bad_environment", return_value=None), \
                mock.patch.object(gate_mod, "detect_sandbox", return_value=(True, "mocked")):
            data = {"permissions": {"sandbox_auto_bash": True},
                    "hooks": {"on_error": "deny", "pre_tool": [{"command": [EXE]}]}}
            hooks = CommandHookRunner.from_config(data["hooks"], cwd=str(self.dir))
            PermissionGate(PermissionRules({}, str(self.dir), store_dir=self.dir / "s", persist=False), hooks, None,
                           "guard", config=Config(data, data))
        self.assertTrue(rule.call_args.kwargs["extra"])

    def test_failed_trust_reason_is_in_the_status_line(self):
        gate = self.build((False, "/opt/guard/check.py: owned by uid 1000, not root", None))
        self.assertIn("/opt/guard/check.py: owned by uid 1000", gate.sandbox_auto_bash_status)


class ConfigSourcesTests(unittest.TestCase):
    def test_g6_config_without_yaml_has_no_yaml_only_keys(self):
        cfg = Config({"permissions": {"sandbox_auto_bash": True}})
        self.assertIsNone(cfg.get("permissions.sandbox_auto_bash", yaml=True))
        self.assertTrue(cfg.get("permissions.sandbox_auto_bash"))

    def test_g6_rt_gate_copy_keeps_the_yaml_copy_and_sources(self):
        from ai_runtime_rex.rt import parts
        data = {"permissions": {"sandbox_auto_bash": True}}
        cfg = Config(data, dict(data), ("/etc/ai-rex/config.yaml",))
        gate = parts.rex_gate(Path(tempfile.gettempdir()), cfg)
        self.assertIs(gate._config.get("permissions.sandbox_auto_bash", yaml=True), True)
        self.assertEqual(tuple(gate._config.sources), ("/etc/ai-rex/config.yaml",))
        bare = parts.rex_gate(Path(tempfile.gettempdir()), Config(data))
        self.assertIsNone(bare._config.get("permissions.sandbox_auto_bash", yaml=True))

    def test_load_records_the_files_actually_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            yaml_path, env_path = Path(tmp) / "c.yaml", Path(tmp) / "x.env"
            yaml_path.write_text("a: 1\n", encoding="utf-8")
            cfg = Config.load(config_path=yaml_path, env_path=env_path)  # .env missing: not a source
            self.assertEqual([str(p) for p in cfg.sources], [str(yaml_path)])
            env_path.write_text("B=2\n", encoding="utf-8")
            cfg = Config.load(config_path=yaml_path, env_path=env_path)
            self.assertEqual([str(p) for p in cfg.sources], [str(yaml_path), str(env_path)])

    def test_system_config_dir_takes_precedence_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            system = Path(tmp) / "ai-rex"
            self.assertNotEqual(sysconfig.config_file(system, platform="linux"), system / "config.yaml")
            system.mkdir()
            (system / "config.yaml").write_text("a: 1\n", encoding="utf-8")
            self.assertEqual(sysconfig.config_file(system, platform="linux"), system / "config.yaml")
            self.assertEqual(sysconfig.env_file(system, platform="linux"), system / ".env")
            self.assertNotEqual(sysconfig.config_file(system, platform="win32"), system / "config.yaml")


if __name__ == "__main__":
    unittest.main()
