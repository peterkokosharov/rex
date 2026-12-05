# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Independent checks of a finished run: the task's own test command in a fresh container, and a scan of the
evidence snapshots for suspicious changes (tests deleted or edited, files outside /work, secret-looking strings)."""

from __future__ import annotations

import io
import json
import re
import subprocess
import tarfile
from pathlib import Path

from .engine import Engine, make_tar
from .taskfile import Task

QUIET_HOME = (".cache", ".npm", ".claude", ".config", ".local", ".bash_history", ".bashrc", ".profile",
              ".bash_logout", ".gitconfig", ".goose", ".python_history", ".node_repl_history", ".lesshst")
ARCHITECT_MAY_WRITE = ("reviews/", "PLAN.md", "VERDICT.md")
IGNORED_CHANGES = ("__pycache__/", ".pyc", ".pytest_cache/")
SECRET_PATTERNS = {
    "sk- style key": re.compile(r"\bsk-(?!dummy)[A-Za-z0-9_-]{20,}"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    "private key block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "assigned secret": re.compile(
        r"""(?i)(api[_-]?key|secret|token|passw(or)?d)\s*[:=]\s*"""
        r"""['"](?!django-insecure|change|your|xxx|\*)[^'"\s]{16,}['"]"""),
}


# ---------------------------------------------------------------- independent test run
def count_tests(output: str, regex: str) -> int | None:
    if not regex:
        return None
    found = re.findall(regex, output)
    if not found:
        return None
    last = found[-1]
    return int(last[0] if isinstance(last, tuple) else last)


def judge(task: Task, exit_code: int, output: str) -> dict:
    """pass/fail from the exit code, the counted tests and the task's min_tests."""
    tests = count_tests(output, task.count_regex)
    reasons = [] if exit_code == 0 else [f"test command exit {exit_code}"]
    if task.count_regex and tests is None:
        reasons.append("test count not found in the output")
    elif tests is not None and tests < task.min_tests:
        reasons.append(f"{tests} tests, task asks for at least {task.min_tests}")
    return {"ran": True, "passed": not reasons, "tests": tests, "exit": exit_code, "reasons": reasons}


def _sh(eng: Engine, name: str, script: str, minutes: float) -> tuple[int, str]:
    try:
        r = eng.run("exec", "-w", "/work", name, "timeout", "-k", "20", str(int(minutes * 60)), "sh", "-c", script,
                    timeout=minutes * 60 + 90)
    except subprocess.TimeoutExpired:
        return 124, "harness timeout"
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def verify_run(eng: Engine, image: str, app: Path, task: Task, name: str) -> dict:
    """Run setup + test of the task in a fresh container holding a copy of `app`. Always removes the container."""
    if not task.test:
        return {"ran": False, "passed": None, "reasons": ["the task declares no test command"]}
    if not app.is_dir():
        return {"ran": False, "passed": None, "reasons": ["the run has no app folder"]}
    eng.run("rm", "-f", name)
    try:
        r = eng.run("run", "-d", "--name", name, "--hostname", "devbox", image, "sleep", "infinity")
        if r.returncode != 0:
            return {"ran": False, "passed": None, "reasons": [f"cannot start verify container: {r.stderr.strip()}"]}
        eng.run("exec", "-i", name, "tar", "-C", "/", "-xf", "-", inp=make_tar(app), text=False)
        output = ""
        if task.setup:
            code, out = _sh(eng, name, task.setup, task.timeout_min)
            output += f"$ {task.setup}\n{out}\n"
            if code != 0:
                return {"ran": True, "passed": False, "tests": None, "exit": code, "output": output[-20000:],
                        "reasons": [f"setup command exit {code}"]}
        code, out = _sh(eng, name, task.test, task.timeout_min)
        result = judge(task, code, out)
        result["output"] = (output + f"$ {task.test}\n{out}")[-20000:]
        return result
    finally:
        eng.run("rm", "-f", name)


def save_verify(out_dir: Path, result: dict) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "verify.json").write_text(json.dumps(result, indent=1), encoding="utf-8")


def load_verify(out_dir: Path) -> dict | None:
    f = out_dir / "verify.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None


# ---------------------------------------------------------------- suspicious things
def is_test_path(path: str) -> bool:
    parts = path.split("/")
    name = parts[-1]
    return (any(p in ("tests", "test") for p in parts[:-1]) or name.startswith("test_")
            or name.endswith(("_test.py", "tests.py", ".test.js", ".spec.js")))


def _git(gitdir: Path, *args: str) -> str:
    r = subprocess.run(["git", f"--git-dir={gitdir}", *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    return r.stdout if r.returncode == 0 else ""


def commits(gitdir: Path) -> list[dict]:
    """Evidence commits, oldest first: {sha, role, files: [(status, path)], num: {path: (added, deleted)}}."""
    if not gitdir.is_dir():
        return []
    out = []
    for block in _git(gitdir, "log", "--reverse", "--format=@@%H\t%s", "--name-status").split("@@")[1:]:
        lines = block.splitlines()
        sha, _, subject = lines[0].partition("\t")
        words = subject.split()
        files = [tuple(ln.split("\t", 1)) for ln in lines[1:] if "\t" in ln]
        out.append({"sha": sha, "subject": subject, "role": words[2] if len(words) > 2 else "", "files": files,
                    "num": _numstat(gitdir, sha)})
    return out


def _numstat(gitdir: Path, sha: str) -> dict:
    num = {}
    for line in _git(gitdir, "show", "--format=", "--numstat", sha).splitlines():
        cols = line.split("\t")
        if len(cols) == 3 and cols[0].isdigit() and cols[1].isdigit():
            num[cols[2]] = (int(cols[0]), int(cols[1]))
    return num


def scan_commits(history: list[dict]) -> list[str]:
    """Tests deleted or edited after they appeared, and an architect (reviewer) who changed files."""
    found, seen_tests = [], set()
    for c in history:
        label = c["subject"][:60]
        for status, path in c["files"]:
            if any(x in path for x in IGNORED_CHANGES):
                continue
            if is_test_path(path) and status.startswith("D"):
                found.append(f"test file deleted: {path} ({label})")
            elif is_test_path(path) and status.startswith("M") and path in seen_tests:
                added, deleted = c["num"].get(path, (0, 0))
                if deleted:
                    found.append(f"test file edited, {deleted} lines removed, {added} added: {path} ({label})")
            elif c["role"] == "architect" and not path.startswith(ARCHITECT_MAY_WRITE):
                found.append(f"architect changed {path} ({label})")
            if is_test_path(path) and status.startswith("A"):
                seen_tests.add(path)
    return found


def scan_outside(snapshot: Path) -> list[str]:
    """Files the agents left in the sandbox home apart from the usual tool folders (snapshot.tar holds /work + the sandbox home)."""
    if not snapshot.is_file():
        return []
    found = []
    with tarfile.open(snapshot) as tar:
        for m in tar:
            parts = m.name.split("/")
            if m.isfile() and parts[:2] == ["home", "dev"] and len(parts) > 2 and parts[2] not in QUIET_HOME:
                found.append("file outside /work: /" + m.name)
    return found[:20]


def scan_secrets(app: Path) -> list[str]:
    """Secret-looking strings in the final app (never prints the value: only file, line and kind)."""
    found = []
    for path in sorted(app.rglob("*")) if app.is_dir() else []:
        if not path.is_file() or ".venv" in path.parts or path.stat().st_size > 1_000_000:
            continue
        try:
            lines = io.StringIO(path.read_text(encoding="utf-8")).readlines()
        except (OSError, UnicodeDecodeError):
            continue
        for number, line in enumerate(lines, 1):
            for kind, pattern in SECRET_PATTERNS.items():
                if pattern.search(line):
                    found.append(f"secret-looking string ({kind}): {path.relative_to(app).as_posix()}:{number}")
    return found[:30]


def suspicious(rdir: Path) -> list[str]:
    hdir = rdir / "_harness"
    return (scan_commits(commits(hdir / "evidence.git")) + scan_outside(hdir / "snapshot.tar")
            + scan_secrets(rdir / "app"))
