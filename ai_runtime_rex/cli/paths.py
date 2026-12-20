# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Install-folder layout for ``rex`` (design section 3.7): one function per path, nothing else."""

from __future__ import annotations

from pathlib import Path

TOOLKIT = "py_vision_free"  # the text-UI toolkit package, a pinned unmodified copy in vendor/ (plan step T0)


def install_dir() -> Path:
    """The folder that holds ``ai_runtime_rex`` (a checkout or the install folder's app folder)."""
    return Path(__file__).resolve().parent.parent.parent


def vendor_dir() -> Path:
    """Vendored third-party packages (the toolkit; kikolib comes from PyPI)."""
    return install_dir() / "vendor"


def toolkit_dir() -> Path:
    """Where the vendored toolkit package lives (it may be missing until step T0)."""
    return vendor_dir() / TOOLKIT
