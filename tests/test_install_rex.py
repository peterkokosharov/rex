# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Install once, then ``rex`` from any folder: the installer writes rex / rex.cmd next to ai-rex, ``rex rt`` equals
``ai-rex``, help / doctor / --version work from another working directory (direct, and on Windows through cmd and
PowerShell finding rex.cmd on PATH). The Windows user PATH step is tested only against a fake layer: no test
touches the real user PATH."""
import io
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from ai_runtime_rex import __version__
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "install_ai_rex.py"
WIN = sys.platform == "win32"
sys.path.insert(0, str(ROOT / "scripts"))
import install_ai_rex as ir  # noqa: E402

winpath = ir.winpath


def _env(extra_path=None):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("AI_REX_", "PYTHONPATH"))}
    if extra_path:
        env["PATH"] = str(extra_path) + os.pathsep + env.get("PATH", "")
    return env


def _run(argv, cwd, env=None):
    r = subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       env=env or _env(), timeout=120)
    return r.returncode, r.stdout, r.stderr


def _launch(dest, name, args):
    return [str(dest / f"{name}.cmd")] + args if WIN else ["sh", str(dest / name)] + args


def _powershell():
    return shutil.which("pwsh") or shutil.which("powershell")


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    dest = tmp_path_factory.mktemp("inst") / "apps" / "ai-rex"
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), str(dest), "--no-path", "--shell", "cmd"],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, r.stderr
    if WIN:
        assert "PATH:      not changed (--no-path)" in r.stdout
    elsewhere = tmp_path_factory.mktemp("project")
    return dest, elsewhere


def test_rex_launchers_sit_next_to_ai_rex(installed):
    dest, _ = installed
    for name in ("rex", "rex.cmd", "ai-rex", "ai-rex.cmd", "winpath.py"):
        assert (dest / name).is_file(), name
    assert b"\r\n" in (dest / "rex.cmd").read_bytes() and b"\r\n" not in (dest / "rex").read_bytes()
    for name in ("rex", "rex.cmd"):
        text = (dest / name).read_text(encoding="utf-8")
        assert "lib" in text and "ai_runtime_rex.cli.launch" in text


@pytest.mark.parametrize("args,expect", [(["--version"], f"rex {__version__}"), (["help"], "rex doctor"),
                                         ([], "modes here:"), (["doctor"], "modes:")])
def test_rex_words_from_another_folder(installed, args, expect):
    dest, elsewhere = installed
    code, out, err = _run(_launch(dest, "rex", args), elsewhere)
    assert code == 0, err
    assert expect in out


def test_doctor_finds_the_install_config(installed):
    dest, elsewhere = installed
    code, out, _ = _run(_launch(dest, "rex", ["doctor"]), elsewhere)
    assert code == 0
    config_line = next(line for line in out.splitlines() if line.strip().startswith("config"))
    assert " yes " in config_line and str(dest / "rex.config") in config_line
    assert "rex rt     works" in out and "rex ui     no: not implemented yet" in out
    assert "rex wizard no: not implemented yet" in out and "rex cli" in out


@pytest.mark.parametrize("mode", ["ui", "wizard"])
def test_planned_modes_not_implemented(installed, mode):
    dest, elsewhere = installed
    code, out, err = _run(_launch(dest, "rex", [mode]), elsewhere)
    assert (code, out) == (2, "") and err.strip().startswith(f"rex {mode}: not implemented yet")


def test_rex_web_help_from_another_folder(installed):
    dest, elsewhere = installed
    code, out, err = _run(_launch(dest, "rex", ["web", "--help"]), elsewhere)
    assert code == 0, err
    assert "usage: rex web" in out and "--workspace" in out


@pytest.mark.parametrize("args", [["--help"], ["--version"], ["--bogus"]], ids=["help", "version", "bad-flag"])
def test_rex_rt_equals_ai_rex(installed, args):
    dest, elsewhere = installed
    expected = _run(_launch(dest, "ai-rex", args), elsewhere)
    assert _run(_launch(dest, "rex", ["rt", *args]), elsewhere) == expected
    assert expected[0] != 0 or expected[1].strip()


@pytest.mark.skipif(not WIN, reason="cmd and PowerShell name lookup is Windows only")
@pytest.mark.parametrize("shell", ["cmd", "powershell"])
@pytest.mark.parametrize("line,expect", [("rex --version", f"rex {__version__}"), ("rex help", "rex doctor"),
                                         ("rex doctor", "modes:"), ("rex rt --help", "usage")])
def test_rex_on_path_from_cmd_and_powershell(installed, shell, line, expect):
    """The install folder on PATH (only in the child's environment): typing ``rex`` finds rex.cmd."""
    dest, elsewhere = installed
    if shell == "cmd":
        argv = ["cmd", "/d", "/c", line]
    elif _powershell():
        argv = [_powershell(), "-NoProfile", "-NonInteractive", "-Command", f"{line}; exit $LASTEXITCODE"]
    else:
        pytest.skip("no PowerShell")
    code, out, err = _run(argv, elsewhere, _env(dest))
    assert code == 0, err
    assert expect in out


@pytest.mark.skipif(not WIN, reason="cmd lookup is Windows only")
def test_rex_rt_on_path_equals_ai_rex_on_path(installed):
    dest, elsewhere = installed
    env = _env(dest)
    assert _run(["cmd", "/d", "/c", "rex rt --version"], elsewhere, env) == \
        _run(["cmd", "/d", "/c", "ai-rex --version"], elsewhere, env)


# ------------------------------------------------------------------ Windows user PATH, fake layer only

class FakeEnv:
    """Stands in for HKCU\\Environment\\Path."""

    def __init__(self, value="C:\\Windows;%USERPROFILE%\\bin", kind=winpath.REG_EXPAND_SZ):
        self.value, self.kind, self.writes, self.announced = value, kind, 0, 0
        self.fail, self.deleted = False, 0

    def read(self):
        return ("", winpath.REG_EXPAND_SZ) if self.value is None else (self.value, self.kind)

    def write(self, value, kind):
        if self.fail:
            raise OSError(5, "Access is denied")
        self.value, self.kind, self.writes = value, kind, self.writes + 1

    def delete(self):
        if self.fail:
            raise OSError(5, "Access is denied")
        self.value, self.kind, self.deleted = None, None, self.deleted + 1

    def announce(self):
        self.announced += 1


def test_add_appends_once_keeps_type_and_records(tmp_path):
    env = FakeEnv()
    assert winpath.add(tmp_path, env) is True
    assert env.value == f"C:\\Windows;%USERPROFILE%\\bin;{tmp_path.resolve()}" and env.kind == winpath.REG_EXPAND_SZ
    assert (tmp_path / winpath.RECORD).is_file() and env.announced == 1
    assert winpath.add(tmp_path, env) is False and env.writes == 1


def _recased(folder):
    """Entry comparison follows os.path.normcase: case-insensitive on Windows only, so only there is re-casing a no-op."""
    return folder.upper() if os.name == "nt" else folder


def test_present_entry_is_left_alone_and_not_recorded(tmp_path):
    env = FakeEnv(f"C:\\Windows;{_recased(str(tmp_path.resolve()))}\\")
    out = io.StringIO()
    assert winpath.setup(tmp_path, "yes", env, out=out) is False
    assert env.writes == 0 and not (tmp_path / winpath.RECORD).exists()
    assert "already on your user PATH" in out.getvalue()
    assert winpath.remove(tmp_path, env) is None and env.writes == 0  # not ours: never removed


@pytest.mark.parametrize("mode,interactive,answer,added", [
    ("no", True, "y", False), ("ask", False, "y", False), ("ask", True, "", True), ("ask", True, "n", False),
    ("yes", False, "n", True)])
def test_setup_modes(tmp_path, mode, interactive, answer, added):
    env, out = FakeEnv(), io.StringIO()
    assert winpath.setup(tmp_path, mode, env, out=out, ask=lambda q: answer, interactive=interactive) is added
    assert (str(tmp_path.resolve()) in env.value) is added
    assert "PATH:" in out.getvalue()


def test_remove_takes_off_only_the_recorded_entry(tmp_path):
    env = FakeEnv()
    winpath.add(tmp_path, env)
    env.value += ";D:\\other"
    assert winpath.remove(tmp_path, env) == str(tmp_path.resolve())
    assert env.value == "C:\\Windows;%USERPROFILE%\\bin;D:\\other" and env.kind == winpath.REG_EXPAND_SZ
    assert not (tmp_path / winpath.RECORD).exists()


def test_install_with_path_then_uninstall_cleans_up(tmp_path, monkeypatch, capsys):
    """The installer's --path step and its uninstall, in-process with the fake layer in place of the registry."""
    if not WIN:
        pytest.skip("the PATH step runs on Windows only")
    env = FakeEnv()
    monkeypatch.setattr(winpath, "UserEnvironment", lambda: env)
    dest = tmp_path / "apps" / "ai-rex"
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), str(dest), "--path", "--shell", "cmd"])
    assert ir.main() == 0
    assert str(dest.resolve()) in env.value and "added" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--uninstall", str(dest)])
    assert ir.main() == 0
    assert env.value == "C:\\Windows;%USERPROFILE%\\bin" and not dest.exists()
    assert "from the user PATH" in capsys.readouterr().out


def test_reg_sz_is_kept_through_add_and_remove(tmp_path):
    env = FakeEnv("C:\\Windows;D:\\tools", kind=winpath.REG_SZ)
    assert winpath.add(tmp_path, env) is True and env.kind == winpath.REG_SZ
    assert winpath.remove(tmp_path, env) == str(tmp_path.resolve())
    assert env.value == "C:\\Windows;D:\\tools" and env.kind == winpath.REG_SZ


@pytest.mark.parametrize("value", ["C:\\Windows;", "C:\\Windows;;", ";C:\\Windows;;D:\\x;"])
def test_empty_entries_from_trailing_semicolons_are_dropped_sanely(tmp_path, value):
    env = FakeEnv(value)
    winpath.add(tmp_path, env)
    folder = str(tmp_path.resolve())
    assert env.value.endswith(";" + folder) and ";;" not in env.value and not env.value.startswith(";")
    assert winpath.remove(tmp_path, env) == folder
    assert env.value == ";".join(e for e in value.split(";") if e) and env.deleted == 0


def test_re_cased_entry_with_trailing_slash_is_still_removed(tmp_path):
    env = FakeEnv("C:\\Windows")
    winpath.add(tmp_path, env)
    folder = str(tmp_path.resolve())
    env.value = env.value.replace(folder, _recased(folder) + "\\")  # the user edited the entry meanwhile
    assert winpath.remove(tmp_path, env) == folder
    assert env.value == "C:\\Windows" and not (tmp_path / winpath.RECORD).exists()


def test_last_entry_removed_deletes_the_value(tmp_path):
    env = FakeEnv("")
    winpath.add(tmp_path, env)
    assert env.value == str(tmp_path.resolve())
    assert winpath.remove(tmp_path, env) == str(tmp_path.resolve())
    assert env.deleted == 1 and env.value is None and env.writes == 1  # deleted, not written as ""


def test_failed_registry_write_leaves_no_record(tmp_path):
    env = FakeEnv()
    env.fail = True
    with pytest.raises(OSError):
        winpath.add(tmp_path, env)
    assert not (tmp_path / winpath.RECORD).exists() and env.announced == 0


def test_failed_registry_write_on_remove_keeps_the_record(tmp_path):
    env = FakeEnv()
    winpath.add(tmp_path, env)
    env.fail = True
    with pytest.raises(OSError):
        winpath.remove(tmp_path, env)
    assert (tmp_path / winpath.RECORD).is_file() and str(tmp_path.resolve()) in env.value
    env.fail = False
    assert winpath.remove(tmp_path, env) == str(tmp_path.resolve())


def test_install_survives_a_failing_registry_write(tmp_path, monkeypatch, capsys):
    if not WIN:
        pytest.skip("the PATH step runs on Windows only")
    env = FakeEnv()
    env.fail = True
    monkeypatch.setattr(winpath, "UserEnvironment", lambda: env)
    dest = tmp_path / "apps" / "ai-rex"
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), str(dest), "--path", "--shell", "cmd"])
    assert ir.main() == 0
    out = capsys.readouterr().out
    assert "PATH: not changed (" in out and "Access is denied" in out and "Traceback" not in out
    assert (dest / "rex.cmd").is_file() and not (dest / winpath.RECORD).exists()
    assert env.value == "C:\\Windows;%USERPROFILE%\\bin"


def test_uninstall_cmd_takes_the_path_entry_off_first():
    text = ir.UNINSTALL_CMD
    assert text.index("winpath.py\" remove") < text.index("rd /s /q")
    assert 'if exist "%AIREX_DIR%.ai-rex-path"' in text


# ------------------------------------------------------------------ Linux / macOS wrappers

def test_bin_dir_gets_ai_rex_and_rex_wrappers(tmp_path):
    dest, bin_dir = tmp_path / "apps" / "ai-rex", tmp_path / "bin"
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), str(dest), "--bin-dir", str(bin_dir), "--no-path"],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, r.stderr
    assert ir.wrapper_target(bin_dir / "rex") == str(dest.resolve())
    assert (bin_dir / "rex").read_text(encoding="utf-8").rstrip().endswith(f'/rex" "$@"'.replace('"', "") + '"') \
        or "rex" in (bin_dir / "rex").read_text(encoding="utf-8").splitlines()[-1]
    assert len((dest / ir.WRAPPER_RECORD).read_text(encoding="utf-8").splitlines()) == 2
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), "--uninstall", str(dest)],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert not dest.exists() and not (bin_dir / "rex").exists() and not (bin_dir / "ai-rex").exists()


@pytest.mark.skipif(WIN or shutil.which("sh") is None, reason="POSIX sh")
def test_folder_uninstall_sh_removes_both_wrappers(tmp_path):
    dest, bin_dir = tmp_path / "apps" / "ai-rex", tmp_path / "bin"
    assert subprocess.run([sys.executable, "-I", str(SCRIPT), str(dest), "--bin-dir", str(bin_dir)],
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=180).returncode == 0
    r = subprocess.run(["sh", str(dest / "uninstall.sh")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert not (bin_dir / "rex").exists() and not (bin_dir / "ai-rex").exists() and not dest.exists()
