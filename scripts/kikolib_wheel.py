#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
"""The pinned kikolib wheel for the installs that carry kikolib themselves (Windows zip, installer, deb).

The wheel is downloaded from PyPI once (standard library HTTPS; pip as a fallback, e.g. for a configured index),
at build or install time, into a cache (default <repo>/build/kikolib-wheel,
never committed) and checked against a pinned SHA-256. A copy already in the cache is used without network, so a
build or an install from a checkout works offline after the first download (or after the wheel was put there by
hand). kikolib is pure Python, so installing the wheel = unpacking its kikolib/ and dist-info folders into the
folder that is on the app's PYTHONPATH. The pip-installed wheel (pyproject) takes kikolib as a normal dependency.

    python -I scripts/kikolib_wheel.py version         print the pinned version
    python -I scripts/kikolib_wheel.py path            print the cached wheel (download it when missing)
    python -I scripts/kikolib_wheel.py extract DEST    unpack into DEST (DEST/kikolib, DEST/kikolib-*.dist-info)
    python -I scripts/kikolib_wheel.py extras STAGE    unpack into STAGE, print pkgkit "--extra SRC=DEST" values
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.3.1"
WHEEL = f"kikolib-{VERSION}-py3-none-any.whl"
SHA256 = "9b5c164e93f0a0e31be26091fadf2d01e50fcc6831868dcfc3c66eb3b7bd9f35"
CACHE = ROOT / "build" / "kikolib-wheel"
PYPI_JSON = f"https://pypi.org/pypi/kikolib/{VERSION}/json"
PREFIXES = ("kikolib/", f"kikolib-{VERSION}.dist-info/")


def _sha_ok(path: Path) -> bool:
    return path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == SHA256


def _download_https(wheel: Path) -> str:
    """Fetch the wheel that PyPI's JSON lists for VERSION into ``wheel``; '' on success, else the reason."""
    try:
        with urllib.request.urlopen(PYPI_JSON, timeout=60) as resp:
            urls = [u["url"] for u in json.load(resp)["urls"] if u.get("filename") == WHEEL]
        if not urls:
            return f"{WHEEL} not listed at {PYPI_JSON}"
        with urllib.request.urlopen(urls[0], timeout=120) as resp:
            data = resp.read()
    except (OSError, ValueError, KeyError) as exc:
        return f"{PYPI_JSON}: {exc}"
    if hashlib.sha256(data).hexdigest() != SHA256:
        return f"{urls[0]}: checksum mismatch"
    wheel.write_bytes(data)
    return ""


def _download_pip(cache: Path) -> str:
    """``pip download`` the pinned wheel into ``cache``; '' on success, else the reason."""
    cmd = [sys.executable, "-m", "pip", "download", f"kikolib=={VERSION}", "--no-deps", "--only-binary=:all:",
           "--disable-pip-version-check", "-q", "-d", str(cache)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"pip: {exc}"
    return "" if r.returncode == 0 else f"pip: {(r.stderr or r.stdout).strip()}"


def wheel_path(cache: Path = CACHE) -> Path:
    """The pinned wheel in ``cache``; downloaded when missing (HTTPS, then pip). SystemExit when it cannot be had."""
    wheel = cache / WHEEL
    if _sha_ok(wheel):
        return wheel
    cache.mkdir(parents=True, exist_ok=True)
    reasons = [_download_https(wheel)]
    if reasons[0]:
        reasons.append(_download_pip(cache))
    if not _sha_ok(wheel):
        raise SystemExit(f"kikolib {VERSION}: no usable {WHEEL} in {cache} and the download failed. Offline: put "
                         "the wheel from PyPI there.\n" + "\n".join(r for r in reasons if r))
    return wheel


def extract(dest: Path, cache: Path = CACHE) -> list[Path]:
    """Unpack the wheel's kikolib/ and dist-info into ``dest``; returns the written files."""
    written = []
    with zipfile.ZipFile(wheel_path(cache)) as z:
        for name in z.namelist():
            if not name.startswith(PREFIXES) or name.endswith("/") or ".." in name.split("/"):
                continue
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(name))
            written.append(target)
    return written


def pkgkit_extras(stage: Path, cache: Path = CACHE) -> list[str]:
    """Unpack into ``stage`` and return pkgkit ``--extra`` values that put the files at the payload top level."""
    return [f"{p}={p.relative_to(stage).as_posix()}" for p in extract(stage, cache)]


def main(argv: list[str]) -> int:
    if argv[:1] == ["version"] and len(argv) == 1:
        print(VERSION)
    elif argv[:1] == ["path"] and len(argv) == 1:
        print(wheel_path())
    elif argv[:1] == ["extract"] and len(argv) == 2:
        extract(Path(argv[1]))
    elif argv[:1] == ["extras"] and len(argv) == 2:
        print("\n".join(pkgkit_extras(Path(argv[1]).resolve())))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
