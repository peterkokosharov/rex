# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Step 7l: the guard container never runs as root (static checks of the image and the run lines)."""
from __future__ import annotations

import re
from pathlib import Path

from rex_tools.guard import copyvol

ROOT = Path(__file__).resolve().parent.parent


def test_dockerfile_last_user_is_not_root():
    users = re.findall(r"^USER\s+(\S+)", (ROOT / "Dockerfile").read_text(encoding="utf-8"), re.MULTILINE)
    assert users and users[-1].split(":")[0] not in ("root", "0")


def test_compose_runs_as_1000_without_new_privileges():
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert 'user: "1000:1000"' in text and "no-new-privileges:true" in text


def test_guard_run_lines_drop_root_and_capabilities():
    source = (ROOT / "rex_tools" / "rex_tools" / "guard" / "__init__.py").read_text(encoding="utf-8")
    for needle in ('"--cap-drop"', '"ALL"', '"--user"', '"1000:1000"'):
        assert needle in source
    assert "no-new-privileges" in source
    copy = (ROOT / "rex_tools" / "rex_tools" / "guard" / "copyvol.py").read_text(encoding="utf-8")
    assert '"--user", "1000:1000"' in copy and '"--cap-drop", "ALL"' in copy and "no-new-privileges=true" in copy
    assert copyvol  # imported: the module loads


def test_entrypoint_refuses_root():
    text = (ROOT / "guard" / "entrypoint.py").read_text(encoding="utf-8")
    assert "os.geteuid() == 0" in text
