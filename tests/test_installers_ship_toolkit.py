# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Every installer ships py_vision_free, the toolkit of ``rex cli`` (a local copy, never downloaded).

The Windows zip is really built (pkgkit), extracted into a temp folder and run headless with ``-S`` (no site-packages,
so the test venv cannot hide a missing toolkit). The portable installer is run into a temp folder the same way. The
deb needs g++ and dpkg, so its build script and its staging step are checked instead; the wheel names it as a
dependency.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

from tests.test_kikolib_pypi import zip_kikolib_extras

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("pyvision_local", ROOT / "scripts" / "pyvision_local.py")
pyvision_local = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(pyvision_local)  # type: ignore[union-attr]

# What an installed copy runs for "rex cli" up to the terminal check: the launcher's help, and the TUI module that
# imports the toolkit. -S: no site-packages; the toolkit must come from the install folder.
# -S also drops the site-packages harness (tests/_unelevated/install.py), so the probe loads the harness patch itself
# (test-only; needed when the suite runs as root/Administrator, where rex refuses to start).
_UNELEVATED = Path(__file__).resolve().parent / "_unelevated"
PROBE = (f"import sys; sys.path.append({str(_UNELEVATED)!r}); import rex_unelevated; "
         "from ai_runtime_rex.cli import launch, app, paths; import py_vision_free; "
         "print(py_vision_free.__file__); sys.exit(launch.main(['help']))")


def _run_installed(lib: Path) -> str:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONPATH"] = str(lib)
    r = subprocess.run([sys.executable, "-P", "-S", "-c", PROBE], env=env, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120, cwd=str(lib.parent))
    assert r.returncode == 0, r.stdout + r.stderr
    first = Path(r.stdout.splitlines()[0]).resolve()
    assert lib.resolve() in first.parents, f"py_vision_free came from {first}, not from {lib}"
    assert "rex rt" in r.stdout  # the TUI (rex cli) is hidden in 0.4.0; its toolkit is still shipped
    return r.stdout


def test_local_copy_unpacks_the_package(tmp_path):
    written = pyvision_local.extract(tmp_path / "lib")
    names = {p.relative_to(tmp_path / "lib").as_posix() for p in written}
    assert "py_vision_free/__init__.py" in names and "py_vision_free/app.py" in names
    extras = pyvision_local.pkgkit_extras(tmp_path / "stage")
    assert any(e.endswith("=py_vision_free/__init__.py") for e in extras)


def test_zip_ships_toolkit_and_runs_extracted(tmp_path):
    extras = [a for ex in pyvision_local.pkgkit_extras(tmp_path / "pv-stage") for a in ("--extra", ex)]
    out = subprocess.run([sys.executable, "-I", str(ROOT / "packaging/vendor/pkgkit/build.py"), "--root", str(ROOT),
                          "--app", str(ROOT / "packaging/app.toml"), "--out", str(tmp_path / "dist"),
                          *zip_kikolib_extras(tmp_path), *extras],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
    assert out.returncode == 0, out.stdout + out.stderr
    (zpath,) = (tmp_path / "dist").glob("ai-rex-*-win-x64.zip")
    with zipfile.ZipFile(zpath) as z:
        assert any(n.endswith("/rex/py_vision_free/__init__.py") for n in z.namelist())
        assert not [n for n in z.namelist() if "unelevated" in n], "the test harness must never be shipped"
        top = z.namelist()[0].split("/")[0]
        z.extractall(tmp_path / "x")
    _run_installed(tmp_path / "x" / top / "payload" / "rex")


def test_build_script_passes_the_toolkit_to_the_zip():
    text = (ROOT / "packaging" / "build-win-zip.sh").read_text(encoding="utf-8")
    assert 'add_extras pyvision_local.py "$DIST/pyvision-stage"' in text and 'scripts/$script" extras' in text


def test_portable_installer_ships_toolkit_and_runs(tmp_path):
    spec = importlib.util.spec_from_file_location("install_ai_rex", ROOT / "scripts" / "install_ai_rex.py")
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    dest = mod.install(tmp_path / "ai-rex").parent
    assert (dest / "lib" / "py_vision_free" / "__init__.py").is_file()
    _run_installed(dest / "lib")


def test_deb_stages_the_toolkit(tmp_path):
    text = (ROOT / "packaging" / "build-deb.sh").read_text(encoding="utf-8")
    assert 'scripts/pyvision_local.py" extract "$PYDIR"' in text
    assert pyvision_local.extract(tmp_path / "dist-packages")  # the call the script makes
    assert (tmp_path / "dist-packages" / "py_vision_free" / "__init__.py").is_file()


def test_wheel_depends_on_the_toolkit():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert any(d.startswith("py-vision-free") for d in cfg["project"]["dependencies"])


@pytest.mark.skipif(not (ROOT / "install.sh").is_file(), reason="no install.sh")
def test_install_sh_uses_the_python_installer():
    assert "scripts/install_ai_rex.py" in (ROOT / "install.sh").read_text(encoding="utf-8")


def test_zip_and_deb_ship_a_rex_launcher(tmp_path):
    """``rex cli`` must work after an install, next to ai-rex (zip: rex.cmd in payload/rex; deb: /usr/bin/rex)."""
    app = tomllib.loads((ROOT / "packaging" / "app.toml").read_text(encoding="utf-8"))
    files = {f["dest"]: f["src"] for f in app["payload"]["file"]}
    assert files["rex.cmd"] == "packaging/rex.cmd.in" and files["ai-rex.cmd"] == "packaging/ai-rex.cmd.in"
    text = (ROOT / "packaging" / "rex.cmd.in").read_text(encoding="utf-8")
    assert "ai_runtime_rex.cli.launch" in text and '%~dp0' in text
    deb = (ROOT / "packaging" / "build-deb.sh").read_text(encoding="utf-8")
    assert '> "$STAGE/usr/bin/rex"' in deb and 'chmod 0755 "$STAGE/usr/bin/rex"' in deb
    assert "ai_runtime_rex.cli.launch" in deb and "PYTHONPATH=/usr/lib/python3/dist-packages" in deb
    # the zip really contains it, built like test_zip_ships_toolkit_and_runs_extracted
    extras = [a for ex in pyvision_local.pkgkit_extras(tmp_path / "pv-stage") for a in ("--extra", ex)]
    out = subprocess.run([sys.executable, "-I", str(ROOT / "packaging/vendor/pkgkit/build.py"), "--root", str(ROOT),
                          "--app", str(ROOT / "packaging/app.toml"), "--out", str(tmp_path / "dist"),
                          *zip_kikolib_extras(tmp_path), *extras],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
    assert out.returncode == 0, out.stdout + out.stderr
    (zpath,) = (tmp_path / "dist").glob("ai-rex-*-win-x64.zip")
    with zipfile.ZipFile(zpath) as z:
        names = z.namelist()
        assert any(n.endswith("/rex/rex.cmd") for n in names) and any(n.endswith("/rex/ai-rex.cmd") for n in names)
        rex_cmd = next(n for n in names if n.endswith("/rex/rex.cmd"))
        assert b"\r\n" in z.read(rex_cmd)


def _fake_wheel(folder: Path, version: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    wheel = folder / f"py_vision_free-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as z:
        z.writestr("py_vision_free/__init__.py", f"VERSION = {version!r}\n")
    return wheel


def test_pin_in_the_script_matches_pyproject():
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    spec = next(d for d in deps if d.startswith("py-vision-free"))
    assert spec.replace(" ", "") == "py-vision-free>=1.0.1,<2"
    assert (pyvision_local.MIN_VERSION, pyvision_local.MAX_VERSION) == ((1, 0, 1), (2,))


def test_explicit_wheel_wins_over_the_cache_and_must_match_the_pin(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    _fake_wheel(cache, "1.0.1")
    chosen = _fake_wheel(tmp_path / "mine", "1.2.0")
    monkeypatch.setenv("PY_VISION_FREE_WHEEL", str(chosen))
    assert pyvision_local.find_wheel(cache, tmp_path / "none").name == "py_vision_free-1.2.0-py3-none-any.whl"
    monkeypatch.setenv("PY_VISION_FREE_WHEEL", str(_fake_wheel(tmp_path / "two", "2.0.0")))
    with pytest.raises(SystemExit, match="outside the pin"):
        pyvision_local.find_wheel(cache, tmp_path / "none")
    monkeypatch.setenv("PY_VISION_FREE_WHEEL", str(tmp_path / "missing.whl"))
    with pytest.raises(SystemExit, match="not a file"):
        pyvision_local.find_wheel(cache, tmp_path / "none")


def test_wheels_outside_the_pin_in_cache_or_sibling_are_ignored(tmp_path, monkeypatch):
    monkeypatch.delenv("PY_VISION_FREE_WHEEL", raising=False)
    _fake_wheel(tmp_path / "cache", "1.0.0")
    _fake_wheel(tmp_path / "sib", "2.1.0")
    assert pyvision_local.find_wheel(tmp_path / "cache", tmp_path / "sib") is None
    _fake_wheel(tmp_path / "sib", "1.4.2")
    assert pyvision_local.find_wheel(tmp_path / "cache", tmp_path / "sib").name.startswith("py_vision_free-1.4.2")


def test_installed_copy_without_a_matching_dist_info_is_refused(tmp_path, monkeypatch):
    from importlib.metadata import PackageNotFoundError
    monkeypatch.delenv("PY_VISION_FREE_WHEEL", raising=False)

    def missing(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr("importlib.metadata.version", missing)
    spec = type("Spec", (), {"origin": str(tmp_path / "py_vision_free" / "__init__.py")})
    monkeypatch.setattr("importlib.util.find_spec", lambda name: spec)
    with pytest.raises(SystemExit, match="dist-info"):
        pyvision_local.extract(tmp_path / "lib", tmp_path / "nocache", tmp_path / "nosib")


def test_build_scripts_do_not_hide_a_failing_toolkit_step():
    zip_script = (ROOT / "packaging" / "build-win-zip.sh").read_text(encoding="utf-8")
    assert "< <(" not in zip_script and "|| { echo" in zip_script
    deb_script = (ROOT / "packaging" / "build-deb.sh").read_text(encoding="utf-8")
    assert "kikolib 0.3." not in deb_script and "$KIKOLIB_VERSION" in deb_script
    from tests.test_kikolib_pypi import kikolib_wheel
    assert subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "kikolib_wheel.py"), "version"],
                          capture_output=True, text=True).stdout.strip() == kikolib_wheel.VERSION
