# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The man page installer: ``ai-rex.1`` always, ``rex.1`` outside DEST only when no foreign ``rex.1`` is there; the
record in DEST/.ai-rex-man says what is ours and uninstall removes exactly that."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("install_man", ROOT / "scripts" / "install_man.py")
install_man = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(install_man)


def _world(tmp_path):
    root = tmp_path / "src"
    (root / "docs" / "man").mkdir(parents=True)
    (root / "docs" / "man" / "rex.1").write_text("OUR PAGE\n", encoding="utf-8")
    dest, bin_dir = tmp_path / "apps" / "rex", tmp_path / "home" / "bin"
    return root, dest, bin_dir, tmp_path / "home" / "share" / "man" / "man1"


def test_both_names_are_installed_and_removed_again(tmp_path):
    root, dest, bin_dir, folder = _world(tmp_path)
    install_man.install(root, dest, bin_dir)
    for name in ("ai-rex.1", "rex.1"):
        assert (folder / name).read_text(encoding="utf-8") == "OUR PAGE\n"
        assert (dest / "share" / "man" / "man1" / name).is_file()
    install_man.install(root, dest, bin_dir)  # a reinstall keeps the ownership of its own rex.1
    assert (folder / "rex.1").is_file() and (folder / "rex.1").read_text(encoding="utf-8") == "OUR PAGE\n"
    install_man.remove(dest)
    assert not (folder / "ai-rex.1").exists() and not (folder / "rex.1").exists()


def test_a_foreign_rex_1_is_never_overwritten_or_deleted(tmp_path):
    root, dest, bin_dir, folder = _world(tmp_path)
    folder.mkdir(parents=True)
    (folder / "rex.1").write_text("SOMEONE ELSE\n", encoding="utf-8")
    install_man.install(root, dest, bin_dir)
    assert (folder / "rex.1").read_text(encoding="utf-8") == "SOMEONE ELSE\n"
    assert (folder / "ai-rex.1").read_text(encoding="utf-8") == "OUR PAGE\n"
    assert (dest / "share" / "man" / "man1" / "rex.1").is_file()  # inside our own folder it is ours
    install_man.install(root, dest, bin_dir)
    install_man.remove(dest)
    assert (folder / "rex.1").read_text(encoding="utf-8") == "SOMEONE ELSE\n"
    assert not (folder / "ai-rex.1").exists()
    record = (dest / ".ai-rex-man").read_text(encoding="utf-8")
    assert str(folder / "rex.1") not in record


def test_the_module_carries_the_standard_header():
    head = (ROOT / "scripts" / "install_man.py").read_text(encoding="utf-8").splitlines()[:4]
    assert head[1].startswith("# Copyright (c) 2026") and head[3] == "# Licensed under MIT License"
