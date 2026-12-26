# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-sonnet-5-6
# Licensed under MIT License

"""rex_tools as a library: the three examples, the exports, the version, the host defaults, standalone import."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import rex_tools

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "rex_tools" / "examples"
PACKAGE = ROOT / "rex_tools" / "rex_tools"


def run_example(name: str) -> str:
    done = subprocess.run([sys.executable, str(EXAMPLES / name)], capture_output=True, text=True, timeout=120,
                          cwd=str(EXAMPLES.parent), check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_example_rules():
    out = run_example("01_rules.py")
    assert "bad rule rejected: RuleParseError" in out and "good rule: bash(ls *)" in out
    assert "'git status'                 -> allow (allow)" in out
    assert "'git commit -m fix'          -> ask (ask)" in out
    assert "'git push origin main'       -> deny (deny)" in out
    assert "'echo $(rm -rf /)'           -> deny (deny)" in out
    assert "'unknown-tool --x'           -> ask (default)" in out


def test_example_fileops():
    out = run_example("02_fileops.py")
    assert "read: ['1\\talpha', '2\\tbeta needle', '3\\tgamma']" in out
    assert "outside: PermissionError" in out and "secret name: True" in out
    assert "list (permissions off): {'files': ['notes.txt']}" in out
    assert "grep (permissions off): ['notes.txt']" in out


def test_example_guard_probe():
    out = run_example("03_guard_probe.py")
    assert "Guard is GuardClient: True" in out and "engine name: docker" in out
    assert "explicit, installed=False: problem=True, explicit=True" in out
    assert "the Docker guard engine 'podman'" in out


def test_exports_exist_and_aliases():
    for name in rex_tools.__all__:
        assert hasattr(rex_tools, name), name
    assert rex_tools.Verdict is rex_tools.RuleVerdict and rex_tools.Guard is rex_tools.GuardClient


def test_version_matches_pyproject():
    text = (ROOT / "rex_tools" / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = {attr = "rex_tools.version.__version__"}' in text and rex_tools.__version__ == "0.1.0"
    assert 'readme = "README.md"' in text


def test_readme_names_the_sections_and_examples():
    text = (ROOT / "rex_tools" / "README.md").read_text(encoding="utf-8")
    for heading in ("## The host seam", "## API tour", "## Security notes", "## Run the examples and the tests"):
        assert heading in text
    for example in sorted(p.name for p in EXAMPLES.glob("0*.py")):
        assert example in text


def test_app_toml_payload_lists_every_rex_tools_file():
    import tomllib

    app = tomllib.loads((ROOT / "packaging" / "app.toml").read_text(encoding="utf-8"))
    listed = {f["src"]: f["dest"] for f in app["payload"]["file"] if f["src"].startswith("rex_tools/rex_tools/")}
    wanted = {p.relative_to(ROOT).as_posix(): "rex_tools/" + p.relative_to(PACKAGE).as_posix()
              for p in PACKAGE.rglob("*.py") if "__pycache__" not in p.parts}
    wanted["rex_tools/rex_tools/py.typed"] = "rex_tools/py.typed"
    assert {k: v for k, v in listed.items() if k in wanted} == wanted


def test_standalone_import_without_the_app():
    code = ("import sys, rex_tools\n"
            "bad = sorted(m for m in sys.modules if m.split('.')[0] in ('ai_runtime_rex', 'kikolib', 'runtime',"
            " 'lib_runtime_rex'))\n"
            "print(bad)\n")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    paths = [str(Path(rex_tools.__file__).resolve().parent.parent)]
    if os.environ.get("REXLIB_TEST_INSTALLED") != "1":
        paths.append(str(ROOT / "rexlib"))
    env["PYTHONPATH"] = os.pathsep.join(paths)
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, env=env,
                          cwd=str(ROOT / "tests"), check=False)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"


def test_host_defaults_work_standalone(tmp_path, monkeypatch):
    from rex_tools import host

    monkeypatch.setattr(host, "_hooks", dict(host._hooks))  # reset() below must not unwire the app for later tests
    host.reset()
    monkeypatch.setenv("AI_REX_STATE_DIR", str(tmp_path / "state"))
    try:
        config = host.get_config()
        config.set("k", 1)
        assert config.get("k") == 1 and config.get("missing", "d") == "d"
        assert host.state_home() == tmp_path / "state" and host.own_roots_base() == [tmp_path / "state"]
        host.AuditLogger(tmp_path / "state" / "audit.jsonl").log("act", "res", "ok", user="u", details={"a": 1})
        line = (tmp_path / "state" / "audit.jsonl").read_text(encoding="utf-8").splitlines()[0]
        assert '"action": "act"' in line and '"user": "u"' in line
        assert host.ca_context().__class__.__name__ == "SSLContext"
        assert callable(host.http.client().request)
        host.configure(state_home=lambda: tmp_path / "other")
        assert host.state_home() == tmp_path / "other"
    finally:
        host.reset()


def test_library_wheel_builds_outside_the_repo(tmp_path):
    """The library's own pyproject builds a wheel (dev check; needs setuptools, no network)."""
    import importlib.util
    import shutil
    import zipfile

    if importlib.util.find_spec("setuptools") is None:
        pytest.skip("setuptools missing")
    src = tmp_path / "src"
    shutil.copytree(ROOT / "rex_tools", src, ignore=shutil.ignore_patterns("__pycache__", "*.egg-info", "build", "dist"))
    done = subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "--no-index",
                           "-q", "-w", str(tmp_path / "dist"), str(src)], capture_output=True, text=True, timeout=300,
                          stdin=subprocess.DEVNULL, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    (wheel,) = (tmp_path / "dist").glob("rex_tools-0.1.0-*.whl")
    names = zipfile.ZipFile(wheel).namelist()
    assert "rex_tools/host.py" in names and "rex_tools/py.typed" in names
    assert "rex_tools/permissions/rules.py" in names and "rex_tools/guard/engine.py" in names
    assert {"rex_tools/permissions/data/bash-allow.txt", "rex_tools/permissions/data/bash-deny.txt"} <= set(names)
    meta = zipfile.ZipFile(wheel).read(next(n for n in names if n.endswith("METADATA"))).decode()
    assert "Name: rex-tools" in meta and "Requires-Dist: rexlib-py<0.10,>=0.9.1" in meta
    assert "License-Expression: MIT" in meta and "Author-email: Peter Kokosharov <peter.kokosharov@gmail.com>" in meta


@pytest.mark.skipif(os.environ.get("REX_TOOLS_TEST_INSTALLED") != "1", reason="only in the rex-tools wheel CI job")
def test_installed_copy_is_used_not_the_checkout():
    assert "site-packages" in Path(rex_tools.__file__).parts or "dist-packages" in Path(rex_tools.__file__).parts
    assert Path(rex_tools.__file__).resolve().parent != PACKAGE.resolve()


def test_lazy_getattr_does_not_mask_an_attribute_error_in_a_submodule(monkeypatch):
    import importlib
    real = importlib.import_module

    def broken(name, package=None):
        if name == ".bash":
            raise AttributeError("boom inside bash")
        return real(name, package)

    monkeypatch.setattr(importlib, "import_module", broken)
    with pytest.raises(ImportError, match="boom inside bash"):
        rex_tools.BashTool
    with pytest.raises(AttributeError):
        rex_tools.NoSuchName
