# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Deploy contract of the Claude CLI gateway (cleanup plan step 15).

kiko starts the gateway as ``<python> -I <dir>/scripts/claude_cli_gateway.py --port P --token-file F``. Its
portable install puts the script at ``gateway/scripts/claude_cli_gateway.py``, the ``scripts/cgw/`` package next
to it (when the rex commit has one) and ``procutil.py`` at ``gateway/runtimelib/procutil.py``. These tests run the
script in isolated mode (no current directory, no PYTHONPATH) from the repo and from such a copied layout.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "claude_cli_gateway.py"
PACKAGE = ROOT / "scripts" / "cgw"
FLAGS = ("--port", "--default-model", "--timeout", "--token", "--token-file", "--max-concurrent", "--allow-unsafe",
         "--json-schema", "--no-json-schema")


def _run(script: Path, *args: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(script), *args], cwd=cwd, capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, check=False)


def _portable(tmp_path: Path) -> Path:
    """The layout kiko's installer writes (gateway/scripts + gateway/runtimelib/procutil.py)."""
    scripts = tmp_path / "kiko" / "gateway" / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy2(SCRIPT, scripts / SCRIPT.name)
    if PACKAGE.is_dir():
        shutil.copytree(PACKAGE, scripts / PACKAGE.name, ignore=shutil.ignore_patterns("__pycache__"))
    (scripts.parent / "runtimelib").mkdir()
    shutil.copy2(ROOT / "ai_runtime_rex" / "core" / "procutil.py", scripts.parent / "runtimelib" / "procutil.py")
    return scripts / SCRIPT.name


@pytest.mark.parametrize("where", ["repo", "portable"])
def test_help_lists_every_flag_in_isolated_mode(where, tmp_path):
    script = SCRIPT if where == "repo" else _portable(tmp_path)
    proc = _run(script, "--help", cwd=tmp_path)
    assert proc.returncode == 0, proc.stderr
    for flag in FLAGS:
        assert flag in proc.stdout


@pytest.mark.parametrize("where", ["repo", "portable"])
def test_argument_errors_come_from_main(where, tmp_path):
    script = SCRIPT if where == "repo" else _portable(tmp_path)
    proc = _run(script, "--max-concurrent", "0", cwd=tmp_path)
    assert proc.returncode == 2 and "--max-concurrent must be at least 1" in proc.stderr
    proc = _run(script, "--token-file", str(tmp_path / "missing.txt"), cwd=tmp_path)
    assert proc.returncode == 2 and "cannot read --token-file" in proc.stderr


def test_portable_copy_does_not_import_the_repo(tmp_path):
    """The copied script must work without the rex checkout: it never reaches outside its own folder tree."""
    script = _portable(tmp_path)
    probe = ("import importlib.util, sys; s = importlib.util.spec_from_file_location('g', sys.argv[1]); "
             "m = importlib.util.module_from_spec(s); s.loader.exec_module(m); "
             "print('\\n'.join(sorted({str(getattr(x, '__file__', '') or '') for x in list(sys.modules.values())})))")
    proc = subprocess.run([sys.executable, "-I", "-c", probe, str(script)], cwd=tmp_path, capture_output=True,
                          text=True, timeout=60, stdin=subprocess.DEVNULL, check=False)
    assert proc.returncode == 0, proc.stderr
    loaded = [line for line in proc.stdout.splitlines() if line]
    assert not [p for p in loaded if Path(p).is_relative_to(ROOT) and ".venv" not in p]  # path-wise: a sibling dir "rex-x" is not inside ROOT, loaded
