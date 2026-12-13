# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``rex sysinfo`` (plain text and ``--json``), the install folder's ``container.toml``, ``REX_CONTAINER``, the
launcher from a checkout, and the Sysinfo item of ``rex cli``."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ai_runtime_rex.cli import launch, paths, sysinfo

ROOT = Path(__file__).resolve().parent.parent


def test_plain_text_lists_every_field_with_its_source(capsys, monkeypatch):
    monkeypatch.delenv("REX_CONTAINER", raising=False)
    assert launch.main(["sysinfo"]) == 0
    out = capsys.readouterr().out.splitlines()
    start = out.index(sysinfo.TITLE)   # the start banner comes first; the container rows end at the blank line
    assert "security" in out[start]
    rows = {line.split()[0]: line for line in out[start + 1:out.index("", start)]}
    assert {"os.system", "os.release", "os.distro", "os.machine", "interactive", "host_app", "mode", "channel",
            "hint"} <= set(rows)
    assert rows["channel"].split()[1] == "cli" and rows["channel"].endswith("declared in code")


def test_json_is_the_container_dict(capsys, monkeypatch):
    monkeypatch.setenv("REX_CONTAINER", "host_app=ssh;mode=sandbox")
    assert launch.main(["sysinfo", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert (data["host_app"], data["mode"], data["channel"]) == ("ssh", "sandbox", "cli")
    assert {"field": "mode", "value": "sandbox", "source": "env REX_CONTAINER"} in data["evidence"]


def test_container_toml_in_the_install_folder_beats_the_environment(capsys, monkeypatch, tmp_path):
    (tmp_path / "container.toml").write_text('host_app = "intellij"\n', encoding="utf-8")
    monkeypatch.setattr(paths, "install_dir", lambda: tmp_path)
    monkeypatch.setenv("REX_CONTAINER", "host_app=ssh")
    assert sysinfo.config_path() == tmp_path / "container.toml"
    found = sysinfo.gather()
    assert (found.host_app, found.source_of("host_app")) == ("intellij", "config file")


def test_a_broken_environment_is_shown_as_refused(capsys, monkeypatch):
    monkeypatch.setenv("REX_CONTAINER", "colour=red")
    assert launch.main(["sysinfo"]) == 0
    refused = [line for line in capsys.readouterr().out.splitlines() if line.strip() and line.split()[0] == "refused"]
    assert len(refused) == 1 and "entry 1" in refused[0] and refused[0].endswith("env REX_CONTAINER")
    assert "colour" not in refused[0]  # an unknown key name is never echoed (it may be a pasted secret)


def test_a_deeply_nested_container_toml_does_not_crash_sysinfo(capsys, monkeypatch, tmp_path):
    levels = 1000
    (tmp_path / "container.toml").write_text("channel = " + "[" * levels + "]" * levels + "\n", encoding="utf-8")
    monkeypatch.setattr(paths, "install_dir", lambda: tmp_path)
    monkeypatch.delenv("REX_CONTAINER", raising=False)
    assert launch.main(["sysinfo"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert [line for line in out if line.strip() and line.split()[0] == "refused"][0].endswith("config file")


def test_a_secret_in_rex_container_is_not_printed(capsys, monkeypatch):
    monkeypatch.setenv("REX_CONTAINER", "channel=sk-ant-SECRET")
    assert launch.main(["sysinfo"]) == 0
    assert launch.main(["sysinfo", "--json"]) == 0
    out = capsys.readouterr().out
    assert "SECRET" not in out and "refused" in out


@pytest.mark.parametrize("args", [["--yaml"], ["--json", "--json"], ["x"]])
def test_bad_arguments_are_usage_exit_2(capsys, args):
    assert launch.main(["sysinfo", *args]) == 2
    assert capsys.readouterr().err.strip().endswith(sysinfo.USAGE)


def test_help_names_sysinfo(capsys):
    assert launch.main(["help"]) == 0
    assert "rex sysinfo" in capsys.readouterr().out and "sysinfo [--json]" in launch.USAGE


def test_launcher_from_a_checkout_finds_rexlib():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AI_REX_", "PYTHONPATH", "REX_CONTAINER"))}
    env["PYTHONPATH"] = str(ROOT)
    r = subprocess.run([sys.executable, "-P", "-m", "ai_runtime_rex.cli.launch", "sysinfo", "--json"],
                       stdin=subprocess.DEVNULL, capture_output=True, env=env, cwd=ROOT, timeout=60)
    assert r.returncode == 0, r.stderr.decode()
    data = json.loads(r.stdout)
    assert data["channel"] == "cli" and data["interactive"] is False


def test_tui_has_an_enabled_sysinfo_item_that_shows_the_rows(monkeypatch):
    pytest.importorskip("py_vision_free")
    from py_vision_free.events import command_event
    from py_vision_free.platform.headless import HeadlessTerminal

    from ai_runtime_rex.cli import app as rex_app
    items = [text for title, entries in rex_app.MENUS if title == "~R~ex" for text, _, _ in entries]
    assert "~S~ysinfo" in items
    app = rex_app.RexApp(HeadlessTerminal(100, 30))
    assert app.command_enabled(rex_app.CM_SYSINFO) and rex_app.CM_SYSINFO not in rex_app.LATER
    shown = []
    monkeypatch.setattr(rex_app, "show_report", lambda program, title, text: shown.append((title, text)))
    app.handle_own_command(command_event(rex_app.CM_SYSINFO))
    title, text = shown[0]
    assert title == "Sysinfo" and rex_app.SYSINFO_FOOTER in text
    channel = next(line for line in text.splitlines() if line.startswith("channel"))
    assert channel.split()[1] == "tui" and channel.endswith("declared in code")
