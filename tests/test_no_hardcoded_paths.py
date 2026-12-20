"""No user-specific absolute path or name in shipped source, and the CLI runs from any folder.

Scans git-tracked source files (not tests, not docs) for drive paths into a user profile or the dev folder, /home/<name>,
/Users/<name>, and the developer's account names. Allowlist = exact lines, each with a reason."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SUFFIXES = {".py", ".sh", ".cmd", ".ps1", ".toml", ".cfg", ".example"}
BAD = re.compile(r"[A-Za-z]:[\/]+(?:Users|private)\b|/[a-z]/Users\b|/home/[A-Za-z]|/Users/[A-Za-z]|a1bg546136|petark",
                 re.IGNORECASE)

# (file, exact stripped line) -> reason
ALLOWED = {
    ("ai_runtime_rex/core/agent/prompt.py",
     'Workspace: the current directory. Use RELATIVE paths such as "src/Main.java" or "README.md". '
     'Never pass absolute paths like "/home/user/project/..." - the tool sandbox rejects them.'):
        "generic example path shown to the model, not a real user",
}


def _tracked() -> list[str]:
    run = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, timeout=60,
                         stdin=subprocess.DEVNULL)
    if run.returncode == 128:
        pytest.skip("not inside a git work tree (export without .git): git ls-files is unavailable")
    run.check_returncode()
    out = run.stdout
    # vendor/inventory: unmodified machine-inventory (pinned); its catalog lists well-known system folders such as
    # /Library/Java/JavaVirtualMachines/<jdk>/Contents/Home and /home/linuxbrew, which are not user paths.
    return [f for f in out.splitlines() if Path(f).suffix in SUFFIXES
            and not f.startswith(("tests/", "docs/", "vendor/inventory/"))]


def test_no_user_specific_paths_in_source():
    found = []
    for rel in _tracked():
        path = ROOT / rel
        if not path.is_file():
            continue
        for no, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if BAD.search(line) and (rel, line.strip()) not in ALLOWED:
                found.append(f"{rel}:{no}: {line.strip()[:120]}")
    assert not found, "user-specific paths:\n" + "\n".join(found)


def test_cli_help_runs_from_another_folder(tmp_path):
    """cwd outside the repo, -I (no PYTHONPATH): the CLI imports and prints --help."""
    code = f"import sys; sys.path[:0] = [{str(ROOT)!r}]; sys.argv = ['ai-rex', '--help']\nimport runpy; runpy.run_module('runtime', run_name='__main__')"
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=120,
                       stdin=subprocess.DEVNULL, cwd=tmp_path)
    assert r.returncode == 0 and "usage: ai-rex" in r.stdout, (r.stdout[-300:], r.stderr[-500:])
