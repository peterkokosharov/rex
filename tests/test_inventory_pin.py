# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The vendored machine-inventory copy is unmodified: its files hash to the pin in vendor/INVENTORY.PIN."""
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor" / "inventory"


def tree_hash(folder: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        data = path.read_bytes().replace(b"\r\n", b"\n")
        digest.update(path.relative_to(folder).as_posix().encode() + b"\0" + hashlib.sha256(data).hexdigest().encode() + b"\n")
    return digest.hexdigest()


def pin() -> dict[str, str]:
    rows = [line.split("=", 1) for line in (ROOT / "vendor" / "INVENTORY.PIN").read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#")]
    return dict(rows)


def test_vendored_inventory_matches_the_pin():
    assert tree_hash(VENDOR) == pin()["sha256"], "vendor/inventory was edited; vendor a new release instead"


def test_no_tests_are_vendored():
    assert not list(VENDOR.rglob("test_*.py")) and not (VENDOR / "tests").exists()


def test_vendored_version_is_the_pinned_one():
    import re
    text = (VENDOR / "__init__.py").read_text(encoding="utf-8")
    assert re.search(r'__version__ = "%s"' % re.escape(pin()["version"]), text)
