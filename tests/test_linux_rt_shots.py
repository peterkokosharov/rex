# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""scripts/linux_rt_shots.py (the helper of docs/testing/LINUX-RT-RUNBOOK.md) parses and its pure parts work."""
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "linux_rt_shots.py"


def _load():
    spec = importlib.util.spec_from_file_location("linux_rt_shots", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["linux_rt_shots"] = mod  # dataclasses look the module up by name
    spec.loader.exec_module(mod)
    return mod


def test_list_and_dry_run_need_no_tmux():
    for flag in ("--list", "--dry-run"):
        r = subprocess.run([sys.executable, "-I", str(SCRIPT), flag], capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL)
        assert r.returncode == 0, r.stderr
        assert "T05" in r.stdout or "scenarios" in r.stdout


def test_scenario_ids_unique_and_selectable():
    m = _load()
    ids = [s.id for s in m.SCENARIOS]
    assert len(ids) == len(set(ids))
    assert [s.id for s in m.select("E1,G")] == ["E1", "G1", "G2", "G3", "G4"]


def test_scrub_and_new_text():
    m = _load()
    ctx = m.Ctx(Path("."), Path("."), "", "rex", False, 1.0, ["abcdefgh12"])
    assert ctx.scrub("k abcdefgh12 sk-ABCDEFGH12345") == "k *** ***"
    assert ctx.new_text("a\nrex> ", "a\nrex> hi\nanswer 42\nrex> ") == "answer 42"
    assert m.checks("x\nrex> \n", r"rex>\s*$").verdict == "PASS"
    assert m.checks("x", r"nope").verdict == "FAIL"
