# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Every way to get help lists ALL modes with the honest status of ``launch.STATUS``: ``rex help``,
``rex help MODE``, ``rex MODE --help``, the man page, README.md and docs/WINDOWS.md; the installer places the man page."""
import subprocess
import sys
from pathlib import Path

import pytest

from ai_runtime_rex.cli import helptext, launch

ROOT = Path(__file__).resolve().parents[1]
MODES = list(launch.STATUS)
EXPECTED = ["rt", "cli", "autodiscovery", "wizard", "ui", "web", "llmproxy", "mcp-server", "doctor", "sysinfo", "help"]
M = launch.Machine(True, True, "test", True, "test")


def launch_label(mode):
    from ai_runtime_rex.appkit.modes import label
    return label(mode)


def _man() -> str:
    return (ROOT / "docs" / "man" / "rex.1").read_text(encoding="utf-8").replace("\\-", "-").replace("\n", " ")


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_the_mode_list_is_the_agreed_one():
    assert MODES == EXPECTED and list(helptext.MODES) == EXPECTED
    assert set(launch.PLANNED) == {"wizard", "ui", "web", "llmproxy", "mcp-server"}
    assert [n for n, _, _ in launch.modes(M)] == EXPECTED


def test_status_words():
    assert launch.STATUS["rt"] == "works" and launch.STATUS["doctor"] == "works"
    assert launch.STATUS["cli"] == "works: chat; menus partly not implemented yet"
    for mode in ("wizard", "ui", "llmproxy", "mcp-server"):
        assert launch.STATUS[mode] == launch.NOT_IMPLEMENTED
    assert launch.STATUS["autodiscovery"].startswith("works") and launch.STATUS["sysinfo"].startswith("works")
    assert launch.STATUS["web"].startswith(launch.NOT_IMPLEMENTED) and "feat/web" in launch.STATUS["web"]


def test_overview_lists_every_mode_with_status(capsys):
    text = _flat(helptext.overview(M, "9.9"))
    for mode in MODES:
        assert f"rex {mode}" in text
        assert f"status: {launch.STATUS[mode]}" in text
    assert "rex help MODE" in text


@pytest.mark.parametrize("mode", MODES)
def test_help_for_each_mode(capsys, mode):
    for argv in (["help", mode], [mode, "--help"]) if mode != "rt" else (["help", mode],):
        assert launch.main(argv) == 0
        out = capsys.readouterr().out
        assert f"rex {mode}" in out and "options:" in out and f"status: {launch.STATUS[mode]}" in _flat(out)


def test_unknown_help_topic(capsys):
    assert launch.main(["help", "nope"]) == launch.EXIT_USAGE
    assert "unknown mode 'nope'" in capsys.readouterr().err


def test_auto_and_autodiscovery_are_the_same_command(capsys, monkeypatch):
    from ai_runtime_rex.appkit import autodiscovery
    calls = []
    monkeypatch.setattr(autodiscovery, "main", lambda words: calls.append(words) or 0)
    assert launch.ALIASES == {"auto": "autodiscovery"} and launch.canonical("auto") == "autodiscovery"
    assert launch.main(["auto", "--quick"]) == 0 and launch.main(["autodiscovery", "--quick"]) == 0
    assert calls == [["--quick"], ["--quick"]]


def test_help_auto_works_and_names_the_long_word(capsys):
    assert launch.main(["help", "auto"]) == 0
    out = capsys.readouterr().out
    assert "rex auto (autodiscovery)" in out and "rex autodiscovery" in out and "~/tools first" in out
    assert launch.main(["auto", "--help"]) == 0
    assert "rex auto (autodiscovery)" in capsys.readouterr().out


def test_llmproxy_is_planned(capsys):
    assert launch.main(["llmproxy"]) == launch.EXIT_USAGE
    assert launch.main(["llmproxy", "--port", "8080"]) == launch.EXIT_USAGE
    assert capsys.readouterr().err.strip().splitlines()[0] == (
        "rex llmproxy: not implemented yet (planned: OpenAI-compatible proxy on --port using rex's models)")
    assert "--port" in launch.USAGE


def test_mcp_server_is_planned(capsys):
    assert launch.main(["mcp-server", "--stdio"]) == launch.EXIT_USAGE
    assert capsys.readouterr().err.strip() == (
        "rex mcp-server: not implemented yet (planned: serves rex's tools over MCP, stdio or --port)")
    assert "--stdio" in launch.USAGE


def test_man_page_has_sections_every_mode_and_status():
    man, text = (ROOT / "docs" / "man" / "rex.1").read_text(encoding="utf-8"), _man()
    for section in ("NAME", "SYNOPSIS", "DESCRIPTION", "MODES", "FILES", "ENVIRONMENT", "EXIT STATUS", "EXAMPLES",
                    "SEE ALSO"):
        assert f".SH {section}\n" in man
    section = text.split(".SH MODES ", 1)[1].split(".SH FILES", 1)[0]
    for mode in MODES:
        label = launch_label(mode)
        assert f".B rex {label}\n" in man, mode
        part = section.split(f".B rex {label} ", 1)[1].split(" .TP", 1)[0]
        assert _flat(f"Status: {launch.STATUS[mode]}") in _flat(part), mode
    for word in ("rex.config", "state/", "KIKO_API_KEY", "AI_REX_"):
        assert word in text


@pytest.mark.parametrize("path", ["README.md", "docs/WINDOWS.md"])
def test_docs_list_every_mode_and_status(path):
    text = _flat((ROOT / path).read_text(encoding="utf-8"))
    for mode in MODES:
        assert f"`{helptext.MODES[mode][0]}`" in text, (path, mode)
        assert f"| {mode} | {helptext.MODES[mode][1]} | {launch.STATUS[mode]} |" in text, (path, mode)
    for pointer in ("rex help", "docs/man/rex.1" if path == "README.md" else "%USERPROFILE%", "autodiscovery"):
        assert pointer in text
    head = text.split("## ", 2)[1] if path == "README.md" else text.split("## ", 1)[1]
    assert "~/rex" in text and "rex autodiscovery" in head and "rex wizard" in head


def test_windows_doc_covers_the_steps():
    text = (ROOT / "docs" / "WINDOWS.md").read_text(encoding="utf-8")
    for word in ("%USERPROFILE%\\apps\\rex", "PATH", "rex.cmd", "ai-rex.cmd", ":4000", "Git Bash",
                 "Windows Terminal", "uninstall", "Sources:"):
        assert word in text, word


def test_installer_places_and_removes_the_man_page(tmp_path):
    script = ROOT / "scripts" / "install_ai_rex.py"
    dest, bin_dir = tmp_path / "share-x" / "rex", tmp_path / "local" / "bin"
    run = lambda *a: subprocess.run([sys.executable, "-I", str(script), *a], capture_output=True, text=True,  # noqa: E731
                                    stdin=subprocess.DEVNULL, timeout=180)
    r = run(str(dest), "--bin-dir", str(bin_dir), "--no-path", "--shell", "cmd")
    assert r.returncode == 0, r.stderr
    inside, outside = dest / "share/man/man1/rex.1", tmp_path / "local/share/man/man1/rex.1"
    page = (ROOT / "docs/man/rex.1").read_bytes()
    assert inside.read_bytes() == page and outside.read_bytes() == page
    r = run("--uninstall", str(dest), "--bin-dir", str(bin_dir))
    assert r.returncode == 0, r.stderr
    assert not dest.exists() and not outside.exists()


def test_windows_md_links_resolve_and_code_spans_have_single_backslashes():
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    text = (root / "docs" / "WINDOWS.md").read_text(encoding="utf-8")
    for target in re.findall(r"\]\(([^)#\s]+)", text):
        if "://" not in target:
            assert (root / "docs" / target).exists(), f"broken link in docs/WINDOWS.md: {target}"
    assert "\\\\`" not in text, "double backslash in a code span"


def test_unbuilt_serving_modes_are_described_in_the_future_tense():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for name in ("README.md", "docs/WINDOWS.md"):
        text = (root / name).read_text(encoding="utf-8")
        section = text.split("## Serving rex to other programs", 1)[1].split("\n## ", 1)[0]
        assert section.count(" will ") >= 8 and "serves your models" not in section, name
