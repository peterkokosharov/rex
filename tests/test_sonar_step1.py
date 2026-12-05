#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Cleanup step 1 (docs/plans/2026-11-29-cleanup-plan.md): the Sonar fixes keep behaviour.

- context.clamp_ratio: the NaN check is now math.isnan (Sonar S1764); NaN still falls back to the default.
- rules.store_path: still SHA-1 of the normalised workspace (S4790 marked non-security), so existing allow
  stores keep their file names.
- GuardClient._command: the container-private tmpfs mounts (S5443 justified) are unchanged.
"""

from __future__ import annotations

import hashlib

from ai_runtime_rex.core.agent.context import COMPACT_RATIO, clamp_ratio
from ai_runtime_rex.core.guard import GuardClient
from ai_runtime_rex.core.permissions.rules import _norm, store_path


def test_clamp_ratio_nan_falls_back_to_default():
    assert clamp_ratio(float("nan")) == COMPACT_RATIO
    assert clamp_ratio("nan") == COMPACT_RATIO
    assert clamp_ratio(float("inf")) == 0.95
    assert clamp_ratio(0.8) == 0.8


def test_store_path_name_is_unchanged_sha1(tmp_path):
    ws = "C:/work/project"
    expected = hashlib.sha1(_norm(ws).encode("utf-8")).hexdigest() + ".yaml"
    assert store_path(ws, tmp_path).name == expected


def test_guard_command_keeps_private_tmpfs(plain_guard):
    cmd = GuardClient(image="test:latest", workspace="/tmp/test")._command()
    pairs = list(zip(cmd, cmd[1:]))
    assert ("--tmpfs", "/tmp") in pairs
    assert ("--tmpfs", "/var/tmp") in pairs
    assert "--read-only" in cmd
