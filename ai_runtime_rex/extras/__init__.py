# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Optional layers on top of the engine (cleanup plan step 12).

- ``orchestrator``: sub-agent orchestration (role policies, ``task`` tool, worktrees); was the top-level
  ``orchestrator`` package.
- ``rex``: the legacy ``REX`` facade (vibe mode / tool-provider mode); was ``ai_runtime_rex.core.rex``.
- ``permissions``: the old role-based permission system (``DefaultPermissionPolicy``,
  ``PermissionCheckingExecutor``); was ``ai_runtime_rex.core.permissions.policy`` / ``.executor``.

``extras`` may import ``ai_runtime_rex.core``; the engine must never import ``extras`` (``tests/test_layering.py``).
Nothing is imported here eagerly, so ``import ai_runtime_rex.extras`` stays cheap.
"""
