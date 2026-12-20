# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""An allow buffer that lives in memory only (the rex web child, ``permissions.allow_buffer_persist=false``).

It keeps the path the buffer file WOULD have, so ``protects()`` still denies writes to the buffer folder (an agent
must not plant a file there that a later plain REPL loads), but it never reads, writes or creates anything.
"""

from __future__ import annotations

import os
from typing import Optional

from .allow_buffer import AllowBuffer, buffer_file, state_dir


class MemoryAllowBuffer(AllowBuffer):
    """:class:`AllowBuffer` without file access; ``path`` is only used by ``protects()``."""

    def __init__(self, workspace: str | os.PathLike[str], size: int) -> None:
        super().__init__(workspace, buffer_file(workspace, state_dir(workspace)), size)

    def _read_file(self) -> list[tuple[str, str, float]]:
        return []

    def _sig(self) -> Optional[tuple[int, int]]:
        return None

    def save(self) -> None:
        return None
