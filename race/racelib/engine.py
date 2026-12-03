# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Container engine (docker or podman, plain CLI), tar helpers, and the host-proxy network address."""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import tarfile
from dataclasses import dataclass
from pathlib import Path

NETWORK = "race-net"
NOT_COPIED = ("work/.venv", "work/.git", "work/node_modules", "work/__pycache__")


class EngineError(RuntimeError):
    pass


@dataclass
class Net:
    """How a container reaches the host proxy: bind = proxy listen address, host = address seen from the box."""
    bind: str
    host: str
    run_args: list[str]
    note: str = ""


class Engine:
    def __init__(self, name: str = "auto"):
        self.name = self._pick(name)

    @staticmethod
    def _pick(name: str) -> str:
        names = ["docker", "podman"] if name == "auto" else [name]
        for candidate in names:
            if shutil.which(candidate):
                return candidate
        raise EngineError(f"container engine not found on PATH (looked for {', '.join(names)})")

    def run(self, *args: str, inp: bytes | None = None, timeout: float | None = None, text: bool = True):
        """subprocess.run of `<engine> args`; never raises on a non-zero exit."""
        kw = {"encoding": "utf-8", "errors": "replace"} if text else {}
        return subprocess.run([self.name, *args], input=inp, capture_output=True, timeout=timeout, text=text, **kw)

    def running(self, name: str) -> bool:
        r = self.run("inspect", "-f", "{{.State.Running}}", name)
        return r.returncode == 0 and r.stdout.strip() == "true"

    def image_exists(self, image: str) -> bool:
        return self.run("image", "inspect", image).returncode == 0

    def read_file(self, name: str, path: str) -> str:
        r = self.run("exec", name, "sh", "-c", f"cat {path} 2>/dev/null || true")
        return r.stdout if r.returncode == 0 else ""

    def work_tar(self, name: str, home: bool = False) -> bytes:
        """/work (and the sandbox home for resume snapshots) as a tar, without the virtual environment."""
        paths = ["work", "home/dev"] if home else ["work"]
        r = self.run("exec", name, "tar", "-C", "/", "--exclude=work/.venv", "-cf", "-", *paths, text=False,
                     timeout=900)
        return r.stdout if r.returncode in (0, 1) else b""

    def net(self, bind: str = "", host: str = "") -> Net:
        """Docker: a private network; the proxy listens on its gateway only. Podman: best effort (see RUNBOOK)."""
        if bind and host:
            return Net(bind, host, [])
        if self.name == "docker":
            self.run("network", "create", NETWORK)  # fails harmlessly when it exists
            r = self.run("network", "inspect", "-f", "{{(index .IPAM.Config 0).Gateway}}", NETWORK)
            gateway = r.stdout.strip()
            if r.returncode != 0 or not gateway:
                raise EngineError(f"cannot read the gateway of docker network {NETWORK}: {r.stderr.strip()}")
            return Net(bind or gateway, host or gateway, ["--network", NETWORK])
        return Net(bind or "0.0.0.0", host or "host.containers.internal", [],
                   "podman: the proxy listens on all interfaces during a run")


def to_mb(text: str) -> float | None:
    """'12.5MiB / 7.7GiB' -> 12.5 (the part before '/')."""
    m = re.match(r"\s*([\d.]+)\s*([kKMGT]?i?B)", text.split("/")[0])
    if not m:
        return None
    unit = m.group(2).upper().replace("I", "")
    return float(m.group(1)) * {"B": 1 / 2**20, "KB": 1 / 1024, "MB": 1, "GB": 1024, "TB": 2**20}.get(unit, 1)


def extract_tar(data: bytes, dest: Path, strip: int = 1, skip: tuple[str, ...] = NOT_COPIED) -> None:
    """Unpack `data` into `dest`, dropping `strip` leading path parts and any path under a `skip` prefix."""
    dest.mkdir(parents=True, exist_ok=True)
    if not data:
        return
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        for member in tar:
            if any(member.name == s or member.name.startswith(s + "/") for s in skip):
                continue
            parts = Path(member.name).parts[strip:]
            if not parts or not (member.isfile() or member.isdir()):
                continue
            member.name = "/".join(parts)
            try:
                tar.extract(member, dest, filter="data")
            except (tarfile.TarError, OSError):
                continue


def make_tar(folder: Path, arcname: str = "work") -> bytes:
    """A folder as a tar whose top-level entry is `arcname`."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        tar.add(folder, arcname=arcname)
    return buf.getvalue()
