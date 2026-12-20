# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``rex``: the full-screen terminal UI of ai-rex (design ``docs/design/2026-11-28-rex-tui.md``).

Importing this package imports nothing else (no engine, no toolkit): ``main`` sets up the toolkit path and only
then loads the application. Not to be confused with ``ai_runtime_rex.core.cli`` (the plain REPL), which nothing
here imports.
"""
