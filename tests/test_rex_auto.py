# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""``rex auto`` / ``rex sysinfo`` on the shared engine (appkit.sysinfo over the vendored inventory), the shared
menu tree (appkit.menus) and its rendering by ``rex cli``, the ``[ui]`` settings reader, the About box values."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ai_runtime_rex.appkit import inv_report, menus, modes, sysinfo, uiconfig
from ai_runtime_rex.appkit import autodiscovery
from ai_runtime_rex.cli import launch

ROOT = Path(__file__).resolve().parent.parent
FAKE_TOOLS = [
    {"name": "git", "category": "vcs", "tags": [], "found": True, "path": "/u/bin/git", "version": "2.47.1",
     "source": "path", "flags": [], "kind": None, "vendor": None},
    {"name": "python", "category": "runtime", "tags": [], "found": True, "path": "/u/tools/python-3.14.7/python",
     "version": "3.14.7", "source": "tools-folder", "flags": [], "kind": None, "vendor": None},
    {"name": "sonarqube", "category": "analysis", "tags": ["sonar", "server"], "found": True, "path": "/u/tools/sonarqube-26/x",
     "version": "26.8", "source": "tools-folder", "flags": [], "kind": None, "vendor": None},
    {"name": "maven", "category": "build", "tags": [], "found": False, "path": None, "version": None, "source": None,
     "flags": []},
]


def fake_snap(**kw):
    snap = {"schema": "inventory-snapshot/1", "checked_at": "2026-12-13T10:00:00Z", "depth": "quick",
            "machine": {"name": "box", "os": "Windows 11", "os_version": "10.0", "arch": "AMD64", "cores": 8,
                        "ram_mb": 16384, "disk_free_gb": 50.0},
            "tools": [dict(t) for t in FAKE_TOOLS], "hosts": [], "extra": {}, "warnings": [],
            "containers": {"wsl": {"version": "2.5", "default_distro": "Ubuntu", "distros": [
                {"name": "Ubuntu", "state": "Running", "wsl_version": 2, "default": True}]}, "findings": []},
            "language": {"ui_language": "bg-BG", "user_locale": "bg-BG", "keyboard_layouts": ["bg-BG"],
                         "console_cp": 65001, "stdout_utf8": True, "warnings": [], "reply_language": "bg"},
            "user_env": {"host": "windows-terminal", "colour": "truecolor", "shell_guess": "bash", "terminal_columns": 120,
                         "terminal_rows": 30, "flags": {"ssh": False, "ci": True}},
            "rex": {"version": "0.4.0", "config": {"backend": "kiko", "model": "sonnet", "base_url": "http://127.0.0.1:4000"},
                    "backend": {"up": True, "detail": "HTTP 200"}}}
    snap.update(kw)
    return snap


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_REX_STATE_DIR", str(tmp_path / "state"))
    return tmp_path / "state"


# ---- modes and aliases (one source) -----------------------------------------------------------------

def test_launch_reexports_the_appkit_tables_and_auto_is_an_alias():
    assert launch.STATUS is modes.STATUS and launch.PLANNED is modes.PLANNED and launch.ALIASES is modes.ALIASES
    assert modes.ALIASES == {"auto": "autodiscovery"} and modes.label("autodiscovery") == "auto (autodiscovery)"
    assert modes.label("doctor") == "doctor"
    assert modes.not_implemented_text("wizard") == (
        "wizard: not implemented yet (planned: allow/deny rex tools and install plug-ins via the plug-in host)")


def test_both_words_run_the_same_code(monkeypatch):
    seen = []
    monkeypatch.setattr(autodiscovery, "main", lambda words: seen.append(words) or 0)
    for word in ("auto", "autodiscovery"):
        assert launch.main([word, "--dry-run"]) == 0
    assert seen == [["--dry-run"], ["--dry-run"]]


# ---- the engine -------------------------------------------------------------------------------------

def test_snapshot_quick_runs_no_command_and_adds_the_rex_part(state):
    from tests.test_inventory_pin import VENDOR  # noqa: F401  (the vendored package must exist)
    calls = []
    snap = sysinfo.snapshot("quick", probe=lambda url: calls.append(url) or (False, "down"),
                            runner=lambda argv, timeout: pytest.fail(f"quick must run nothing: {argv}"))
    assert snap["depth"] == "quick" and snap["rex"]["backend"] == {"up": False, "detail": "down"}
    assert calls and calls[0].startswith("http://127.0.0.1:4000")
    assert {"containers", "language", "user_env"} <= set(snap) and "ports" not in snap


def test_depth_must_be_known():
    with pytest.raises(ValueError):
        sysinfo.snapshot("deep")


def test_save_writes_the_db_in_the_state_folder_and_remembers_the_scan(state):
    snap = fake_snap()
    snap["depth"] = "full"
    counts = sysinfo.save(snap)
    assert Path(counts["db"]) == state / "inventory.db" and (state / "inventory.db").is_file()
    assert counts["tools"] == 3 and counts["facts"] == 3
    assert sysinfo.last_scans() == {"full": "2026-12-13T10:00:00Z", "quick": None}


def test_quick_depth_takes_versions_from_the_inventory(state):
    snap = fake_snap()
    sysinfo.save(snap)
    quick = fake_snap()
    for tool in quick["tools"]:
        tool["version"] = None
    sysinfo._fill_from_db(quick, None)
    assert [t["version"] for t in quick["tools"] if t["found"]] == ["2.47.1", "3.14.7", "26.8"]
    assert "version-from-inventory" in quick["tools"][0]["flags"]


def test_staleness():
    now = datetime(2026, 12, 20, tzinfo=timezone.utc)
    assert sysinfo.is_stale(None) and sysinfo.is_stale("garbage")
    assert not sysinfo.is_stale("2026-12-13T10:00:00Z", days=14, now=now)
    assert sysinfo.is_stale("2026-11-01T10:00:00Z", days=14, now=now)


def test_missing_lists_needed_and_useful():
    lack = sysinfo.missing(fake_snap())
    assert lack["needed"] == [] and "maven" not in lack["needed"] and "docker" in lack["useful"]
    snap = fake_snap()
    snap["tools"] = [t for t in snap["tools"] if t["name"] != "git"]
    snap["tools"][0]["version"] = "3.8.1"
    assert sysinfo.missing(snap)["needed"] == ["git", "python >= 3.10"]


def test_scrub_removes_the_home_folder_and_secrets():
    snap = fake_snap(extra={"path": str(Path.home() / "x"), "key": "sk-abcdefghijklmnop"})
    out = sysinfo.scrub(snap)["extra"]
    assert str(Path.home()) not in out["path"] and out["key"] == "[refused]"


# ---- report, about -----------------------------------------------------------------------------------

def test_report_is_grouped_and_ends_with_the_missing_tools():
    text = "\n".join(inv_report.report_lines(fake_snap()))
    for title in ("runtimes:", "build and packages:", "Sonar:", "version control and shells:", "containers and VMs:"):
        assert title in text or title == "build and packages:"
    assert "sonarqube" in text.split("Sonar:")[1] and "(tools-folder)" in text
    assert "wsl: version 2.5, default Ubuntu" in text
    assert "ai backend: kiko at http://127.0.0.1:4000 is UP (/health only), model sonnet" in text
    assert "missing tools (needed): none" in text and "docker" in text.split("not found")[-1]


@pytest.mark.parametrize("section", inv_report.SECTION_NAMES)
def test_every_section_name_renders(section):
    assert isinstance(inv_report.report_lines(fake_snap(), section), list)


def test_section_filter():
    lines = inv_report.report_lines(fake_snap(), "sonar")
    assert lines[0] == "Sonar:" and len(lines) == 2


def test_about_values_follow_the_menu_definition():
    values = inv_report.about_values(fake_snap(), {"full": None, "quick": "x"})
    assert values["last_full_scan"] == "never: run rex auto" and values["tools"] == "3 tools, 3 installs"
    assert {key for _, key in menus.ABOUT_FIELDS} <= set(values)
    lines = inv_report.about_lines(inv_report.about_values(fake_snap(), {"full": "2026-12-01T00:00:00Z"}))
    assert any("2026-12-01T00:00:00Z (rex auto)" in line for line in lines) and len(lines) == len(menus.ABOUT_FIELDS)


# ---- the CLI -----------------------------------------------------------------------------------------

def test_auto_prints_saves_and_exits_0(state, monkeypatch, capsys):
    monkeypatch.setattr(sysinfo, "snapshot", lambda depth="quick", **kw: {**fake_snap(), "depth": depth})
    assert launch.main(["auto", "--all"]) == 0
    out = capsys.readouterr().out
    assert "runtimes:" in out and "saved to the inventory" in out and (state / "inventory.db").is_file()


def test_dry_run_saves_nothing(state, monkeypatch, capsys):
    monkeypatch.setattr(sysinfo, "snapshot", lambda depth="quick", **kw: fake_snap())
    assert launch.main(["auto", "--dry-run"]) == 0
    assert "dry run: nothing was saved" in capsys.readouterr().out and not (state / "inventory.db").exists()


def test_json_and_section(state, monkeypatch, capsys):
    monkeypatch.setattr(sysinfo, "snapshot", lambda depth="quick", **kw: fake_snap())
    assert launch.main(["auto", "--json", "--dry-run"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["missing"]["needed"] == [] and data["snapshot"]["rex"]["backend"]["up"] is True
    assert launch.main(["auto", "--section", "missing", "--dry-run"]) == 0
    assert capsys.readouterr().out.startswith("missing tools (needed)")


@pytest.mark.parametrize("args", [["--section"], ["--section", "nope"], ["--bogus"], ["--json", "--json"]])
def test_auto_usage_errors_exit_2(capsys, args):
    assert launch.main(["auto", *args]) == 2
    assert autodiscovery.USAGE in capsys.readouterr().err


def test_sysinfo_quick_updates_the_inventory_and_says_run_auto(state, monkeypatch, capsys):
    monkeypatch.setattr(sysinfo, "snapshot", lambda depth="quick", **kw: fake_snap())
    assert launch.main(["sysinfo"]) == 0
    out = capsys.readouterr().out
    assert "no full scan yet: run `rex auto`" in out and (state / "inventory.db").is_file()
    assert launch.main(["sysinfo", "--section", "language", "--dry-run"]) == 0
    assert "\nlanguage: ui bg-BG" in capsys.readouterr().out


def test_help_is_fast_and_never_starts_a_subprocess(monkeypatch, capsys):
    monkeypatch.setattr(launch, "show_config", lambda *a, **k: pytest.fail("rex help must not call show_config"))
    assert launch.main(["help"]) == 0
    assert "rex auto (autodiscovery)" in capsys.readouterr().out


# ---- [ui] settings ------------------------------------------------------------------------------------

def test_ui_settings_from_a_temp_config(tmp_path, monkeypatch):
    cfg = tmp_path / "rex.config"
    cfg.write_text("[backend]\ndefault = kiko\n[backend.kiko]\nbase_url = http://127.0.0.1:4000/v1\nmodel = opus\n"
                   "[ui]\nlanguage = bg\ntheme = night\nhide_unbuilt = yes\nabout_extra = hello\n", encoding="utf-8")
    monkeypatch.setenv("AI_REX_CONFIG", str(cfg))
    values = uiconfig.ui_settings(detected_language="de")
    assert (values["language"], values["theme"], values["hide_unbuilt"], values["about_extra"]) == (
        "bg", "night", True, "hello")
    assert (values["backend"], values["model"]) == ("kiko", "opus")
    assert uiconfig.config_summary()["base_url"] == "http://127.0.0.1:4000/v1"


def test_ui_settings_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_REX_CONFIG", str(tmp_path / "missing.config"))
    values = uiconfig.ui_settings(detected_language="bg")
    assert (values["language"], values["theme"], values["hide_unbuilt"], values["model"]) == ("bg", "classic", False, "sonnet")


def test_the_engine_parser_accepts_the_ui_section(tmp_path):
    from ai_runtime_rex.runtime import rexconfig
    rc = rexconfig.parse("[ui]\nlanguage = bg\nhide_unbuilt = yes\n", tmp_path / "rex.config")
    assert rc.ui["language"].value == "bg" and rc.ui["hide_unbuilt"].value is True
    with pytest.raises(rexconfig.RexConfigError):
        rexconfig.parse("[ui]\ncolour = red\n", tmp_path / "rex.config")


# ---- the shared menu tree ----------------------------------------------------------------------------

def test_rex_menu_is_every_mode_but_rt_and_cli():
    ids = [i.id for i in menus.REX.items]
    assert set(ids) == set(modes.STATUS) - {"rt", "cli"} and len(ids) == len(set(ids))
    assert [i.id for i in menus.SYSTEM.items] == ["about", "-", "exit"]
    assert [m.id for m in menus.MENUS][:2] == ["system", "rex"]


def test_unbuilt_items_answer_with_the_planned_text_and_can_be_hidden():
    assert menus.unbuilt_text("web") == menus.UI_UNBUILT["web"] and "rex web" in menus.UI_UNBUILT["web"]
    assert menus.unbuilt_text("ui") == "ui: not implemented yet (planned: " + modes.PLANNED["ui"] + ")"
    assert menus.unbuilt_text("find", "~F~ind") == "Find: not implemented yet"
    assert not menus.is_built("wizard") and menus.is_built("autodiscovery")
    shown = [i.id for i in next(m for m in menus.menus(True) if m.id == "rex").items]
    assert not set(shown) & (set(modes.PLANNED) | set(menus.UI_UNBUILT)) and {"doctor", "sysinfo", "autodiscovery", "help"} <= set(shown)


def test_cli_menus_equal_the_appkit_definition():
    pytest.importorskip("py_vision_free")
    from ai_runtime_rex.cli import app as rex_app
    rendered = [(title, [(text, rex_app.IDS.get(cmd, "-") if text != "-" else "-", shortcut)
                         for text, cmd, shortcut in items]) for title, items in rex_app.MENUS]
    expected = [(m.title, [(i.text, i.id, i.shortcut) for i in m.items]) for m in menus.MENUS]
    assert rendered == expected


def test_every_rex_menu_item_dispatches(monkeypatch):
    pytest.importorskip("py_vision_free")
    from py_vision_free.events import command_event
    from py_vision_free.platform.headless import HeadlessTerminal

    from ai_runtime_rex.cli import actions, app as rex_app
    for mode in ("doctor", "sysinfo", "autodiscovery", "help"):
        monkeypatch.setitem(actions.TEXTS, mode, lambda mode=mode: f"text of {mode}")
    monkeypatch.setattr(actions, "about", lambda: ["about text"])
    boxes, windows = [], []
    monkeypatch.setattr(rex_app, "message_box", lambda program, text, title: boxes.append((title, text)))
    monkeypatch.setattr(rex_app, "show_report", lambda program, title, text: windows.append((title, text)))
    app = rex_app.RexApp(HeadlessTerminal(100, 30))
    for item in menus.REX.items:
        app.handle_own_command(command_event(rex_app.COMMANDS[item.id]))
    assert [t for t, _ in windows] == ["Doctor", "Sysinfo", "Autodiscovery", "Help"]
    assert windows[2][1] == "text of autodiscovery"
    planned = [text for _, text in boxes]
    for mode in ("wizard", "llmproxy", "mcp-server", "ui"):
        assert modes.not_implemented_text(mode) in planned
    assert menus.UI_UNBUILT["web"] in planned
    app.handle_own_command(command_event(rex_app.CM_ABOUT))
    assert boxes[-1] == ("About", "about text")


def test_settings_item_shows_the_values_read_only(monkeypatch, tmp_path):
    pytest.importorskip("py_vision_free")
    from py_vision_free.events import command_event
    from py_vision_free.platform.headless import HeadlessTerminal

    from ai_runtime_rex.cli import app as rex_app
    monkeypatch.setenv("AI_REX_CONFIG", str(tmp_path / "none.config"))
    boxes = []
    monkeypatch.setattr(rex_app, "message_box", lambda program, text, title: boxes.append((title, text)))
    rex_app.RexApp(HeadlessTerminal(100, 30)).handle_own_command(command_event(rex_app.CM_SETTINGS))
    title, text = boxes[0]
    assert title == "Settings" and "theme" in text and "classic" in text and "not implemented yet" in text


def test_no_menu_literals_are_left_in_the_cli():
    source = (ROOT / "ai_runtime_rex" / "cli" / "app.py").read_text(encoding="utf-8")
    assert "~R~ex" not in source and "~D~octor" not in source
