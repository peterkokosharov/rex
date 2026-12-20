# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``rex rt`` with no arguments (``python -m ai_runtime_rex.rt``); ``rex rt ARGS`` stays ``ai-rex ARGS``.

Importing the engine first puts a checkout's ``rexlib/`` project folder on ``sys.path`` (and refuses a wrong
installed rexlib), as for ai-rex; the rex tools need the engine anyway.
"""

import ai_runtime_rex.core  # noqa: F401
