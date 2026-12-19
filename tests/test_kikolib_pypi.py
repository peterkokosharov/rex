# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
"""kikolib comes from PyPI (kikolib>=0.3.1,<0.4), never from a vendored copy.

The test venv has it pip-installed (.venv-test: pip install kikolib==0.3.1). One pin for everything that carries
kikolib itself: scripts/kikolib_wheel.py (zip, installer, deb) and the guard image (Dockerfile).
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("kikolib_wheel", ROOT / "scripts" / "kikolib_wheel.py")
kikolib_wheel = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(kikolib_wheel)  # type: ignore[union-attr]


def zip_kikolib_extras(tmp_path: Path) -> list[str]:
    """pkgkit build.py arguments that put the pinned kikolib into the zip payload (as packaging/build-win-zip.sh)."""
    return [arg for ex in kikolib_wheel.pkgkit_extras(tmp_path / "kikolib-stage") for arg in ("--extra", ex)]


def test_installed_kikolib_is_0_3_and_not_vendored():
    import kikolib

    major, minor, patch = (int(x) for x in kikolib.__version__.split(".")[:3])
    assert (major, minor) == (0, 3) and patch >= 1
    assert not (ROOT / "vendor" / "kikolib" / "__init__.py").exists()
    assert "vendor" not in Path(kikolib.__file__).resolve().parts


def test_http_backend_pinned_to_stdlib():
    import ai_runtime_rex.core  # noqa: F401  (pins the backend at import)
    from kikolib import http
    from kikolib.http import StdlibBackend

    assert isinstance(http.client(), StdlibBackend)


def _import_with_fake_kikolib(tmp_path: Path, version: str) -> subprocess.CompletedProcess:
    fake = tmp_path / "kikolib"
    fake.mkdir()
    (fake / "__init__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(tmp_path) + os.pathsep + str(ROOT)}
    return subprocess.run([sys.executable, "-c", "import ai_runtime_rex.core"], env=env, capture_output=True, text=True,
                          cwd=str(tmp_path), stdin=subprocess.DEVNULL, timeout=120)


@pytest.mark.parametrize("version", ["0.2.1", "0.3.0", "0.4.0"])
def test_other_kikolib_versions_are_refused(tmp_path, version):
    r = _import_with_fake_kikolib(tmp_path, version)
    assert r.returncode != 0
    assert f"rex needs kikolib>=0.3.1,<0.4; found {version}" in r.stderr
    assert str(tmp_path / "kikolib") in r.stderr


def test_pins_agree():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert cfg["project"]["dependencies"] == ["kikolib>=0.3.1,<0.4", "py-vision-free>=1.0.1,<2"]
    assert "kikolib" not in cfg["tool"]["setuptools"]["packages"]
    assert "kikolib" not in cfg["tool"]["setuptools"]["package-dir"]
    assert kikolib_wheel.VERSION == "0.3.1"
    assert f'"kikolib=={kikolib_wheel.VERSION}"' in (ROOT / "Dockerfile").read_text(encoding="utf-8")


def test_wheel_unpacks_kikolib_and_its_metadata(tmp_path):
    written = kikolib_wheel.extract(tmp_path / "lib")
    names = {p.relative_to(tmp_path / "lib").as_posix() for p in written}
    assert "kikolib/__init__.py" in names and "kikolib/http.py" in names
    assert f"kikolib-{kikolib_wheel.VERSION}.dist-info/METADATA" in names
    assert not [n for n in names if not n.startswith(kikolib_wheel.PREFIXES)]
    extras = kikolib_wheel.pkgkit_extras(tmp_path / "stage")
    assert any(e.endswith("=kikolib/__init__.py") for e in extras)


def test_yaml_config_is_read_only(tmp_path):
    from ai_runtime_rex.core.config import Config
    from ai_runtime_rex.core.config.sources import FileSource

    with pytest.raises(NotImplementedError, match="read-only"):
        FileSource(tmp_path / "c.yaml").save({"a": 1})
    with pytest.raises(NotImplementedError, match="read-only"):
        Config({}).save(tmp_path / "c.yaml")
