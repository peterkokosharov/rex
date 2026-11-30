#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""py_vision_free (the text-UI toolkit of ``rex cli``) for the installs that carry it themselves (zip, installer, deb).

Never downloaded. The source is the first of: a wheel already in the cache (build/pyvision-wheel), a wheel named by
$PY_VISION_FREE_WHEEL, the newest wheel in ../py-vision-free/dist (the sibling checkout), the py_vision_free package
installed in this Python (site-packages). The result is unpacked as the top-level package ``py_vision_free`` (+ its
dist-info when it came from a wheel) into the folder that is on the app's PYTHONPATH. The pip-installed wheel
(pyproject) takes py-vision-free as a normal dependency instead.

    python -I scripts/pyvision_local.py extract DEST    unpack into DEST (DEST/py_vision_free, ...)
    python -I scripts/pyvision_local.py extras STAGE    unpack into STAGE, print pkgkit "--extra SRC=DEST" values
"""
from __future__ import annotations

import importlib.util
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "build" / "pyvision-wheel"
SIBLING_DIST = ROOT.parent / "py-vision-free" / "dist"
PACKAGE = "py_vision_free"
PREFIXES = (PACKAGE + "/", PACKAGE + "-")  # the package and its <name>-<ver>.dist-info


def _version(path: Path) -> tuple[int, ...]:
    m = re.match(PACKAGE + r"-(\d+(?:\.\d+)*)-", path.name)
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def _newest(folder: Path) -> Path | None:
    wheels = sorted(folder.glob(PACKAGE + "-*-py3-none-any.whl"), key=_version) if folder.is_dir() else []
    return wheels[-1] if wheels else None


def find_wheel(cache: Path = CACHE, sibling: Path = SIBLING_DIST) -> Path | None:
    """A local wheel (cache, $PY_VISION_FREE_WHEEL, sibling checkout dist); a found one is copied into the cache."""
    env = os.environ.get("PY_VISION_FREE_WHEEL")
    found = _newest(cache) or (Path(env) if env and Path(env).is_file() else None) or _newest(sibling)
    if found is not None and found.parent != cache:
        cache.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(found, cache / found.name)
        found = cache / found.name
    return found


def _extract_wheel(wheel: Path, dest: Path) -> list[Path]:
    written = []
    with zipfile.ZipFile(wheel) as z:
        for name in z.namelist():
            if not name.startswith(PREFIXES) or name.endswith("/") or ".." in name.split("/"):
                continue
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(name))
            written.append(target)
    return written


def _extract_installed(dest: Path) -> list[Path]:
    spec = importlib.util.find_spec(PACKAGE)
    if spec is None or not spec.origin:
        raise SystemExit(f"{PACKAGE}: no local copy found. Put a py_vision_free wheel in {CACHE} (or name it in "
                         f"$PY_VISION_FREE_WHEEL, or build ../py-vision-free), or pip install py-vision-free "
                         "into the Python that runs this script. Nothing is downloaded.")
    src = Path(spec.origin).parent
    shutil.copytree(src, dest / PACKAGE, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return [p for p in (dest / PACKAGE).rglob("*") if p.is_file()]


def extract(dest: Path, cache: Path = CACHE, sibling: Path = SIBLING_DIST) -> list[Path]:
    """Unpack py_vision_free into ``dest``; returns the written files."""
    wheel = find_wheel(cache, sibling)
    return _extract_wheel(wheel, dest) if wheel else _extract_installed(dest)


def pkgkit_extras(stage: Path, cache: Path = CACHE, sibling: Path = SIBLING_DIST) -> list[str]:
    """Unpack into ``stage`` and return pkgkit ``--extra`` values that put the files at the payload top level."""
    return [f"{p}={p.relative_to(stage).as_posix()}" for p in extract(stage, cache, sibling)]


def main(argv: list[str]) -> int:
    if argv[:1] == ["extract"] and len(argv) == 2:
        extract(Path(argv[1]))
    elif argv[:1] == ["extras"] and len(argv) == 2:
        print("\n".join(pkgkit_extras(Path(argv[1]).resolve())))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
