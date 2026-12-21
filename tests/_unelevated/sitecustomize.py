# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""TEST HARNESS ONLY, never shipped. Python children started by tests get this folder on PYTHONPATH
(tests/conftest.py); importing rex_unelevated makes ``rexlib.privilege.is_elevated`` answer False. Children that
ignore PYTHONPATH (``python -I``) are covered by the site-packages install, see install.py."""
import rex_unelevated  # noqa: F401
