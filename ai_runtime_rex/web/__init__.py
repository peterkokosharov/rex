# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""rex web: the browser front-end of rex (design ``docs/design/2026-12-12-rex-web.md``).

The web server imports only the standard library, ``ai_runtime_rex.cli.paths``, ``ai_runtime_rex.cli.launch`` and
``ai_runtime_rex.textmask``;
the engine runs only in the child (``python -m runtime --jsonl``), one per page (design D1, D2).
"""
from ai_runtime_rex import __version__

__all__ = ["__version__"]
