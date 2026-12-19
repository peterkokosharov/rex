# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""rex's own config, .env, state dir and the configured hook scripts are protected from tool writes like .git."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_runtime_rex.core.config import paths
from ai_runtime_rex.core.permissions.base import PermissionResult
from ai_runtime_rex.core.permissions.rules import MODE_GUARD, MODE_LOCAL, PermissionRules


class OwnPathTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        home = self.root / "home"
        patcher = mock.patch.object(Path, "home", return_value=home)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.home = home

    def rules(self, extra=()):
        r = PermissionRules({}, str(self.ws), store_dir=self.root / "store", persist=False)
        r.extra_protected = list(extra)
        return r

    def denied(self, tool, args, mode=MODE_GUARD, extra=()):
        return self.rules(extra).evaluate(tool, args, mode).decision == PermissionResult.DENY

    def test_config_and_env_writes_denied_in_every_mode(self):
        cfg = paths.config_dir() / "config.yaml"
        env = paths.config_dir() / ".env"
        for mode in (MODE_GUARD, MODE_LOCAL):
            for target in (cfg, env):
                self.assertTrue(self.denied("fileops", {"operation": "write", "path": str(target), "content": "x"}, mode))
                self.assertTrue(self.denied("edit", {"path": str(target), "old_string": "a", "new_string": "b"}, mode))

    def test_legacy_config_dir_denied(self):
        legacy = self.home / ".config" / "runtime" / "config.yaml"
        self.assertTrue(self.denied("fileops", {"operation": "write", "path": str(legacy), "content": "x"}))

    def test_state_dir_denied(self):
        state = self.root / "state"
        with mock.patch.dict("os.environ", {"AI_REX_STATE_DIR": str(state)}):
            self.assertTrue(self.denied("fileops", {"operation": "write", "path": str(state / "x.json"), "content": "x"}))

    def test_reads_stay_allowed(self):
        cfg = paths.config_dir() / "config.yaml"
        self.assertFalse(self.denied("fileops", {"operation": "read", "path": str(cfg)}))

    def test_other_files_are_not_affected(self):
        self.assertFalse(self.denied("fileops", {"operation": "write", "path": "notes.txt", "content": "x"}))

    def test_hook_script_paths_denied(self):
        script = self.root / "guard" / "check.py"
        args = {"operation": "write", "path": str(script), "content": "x"}
        self.assertFalse(self.denied("fileops", args))
        self.assertTrue(self.denied("fileops", args, extra=[str(script)]))
        self.assertTrue(self.denied("fileops", {"operation": "write", "path": str(script.parent / "other.py"),
                                                "content": "x"}, extra=[str(script.parent)]))

    def test_relative_path_into_config_denied(self):
        rel = Path(__import__("os").path.relpath(paths.config_dir() / "config.yaml", self.ws))
        self.assertTrue(self.denied("fileops", {"operation": "write", "path": str(rel), "content": "x"}))

    def test_bash_writes_denied(self):
        cfg = (paths.config_dir() / "config.yaml").as_posix()
        for cmd in (f"echo x > {cfg}", f"echo x >> '{cfg}'", f"tee {cfg}", f"sed -i s/a/b/ {cfg}",
                    f"cp /tmp/x {cfg}", f"rm {cfg}", f"python -c 'print(1)' {cfg}"):
            with self.subTest(cmd=cmd):
                self.assertTrue(self.denied("bash", {"command": cmd}), cmd)

    def test_bash_reads_and_unrelated_commands_not_denied(self):
        cfg = (paths.config_dir() / "config.yaml").as_posix()
        for cmd in (f"cat {cfg}", f"grep key {cfg}", "make test", "echo hi > out.txt"):
            with self.subTest(cmd=cmd):
                self.assertFalse(self.denied("bash", {"command": cmd}), cmd)


if __name__ == "__main__":
    unittest.main()
