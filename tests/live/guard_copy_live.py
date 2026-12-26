# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-6
"""Live check of the guard copy mode with a real engine (docs/RUNBOOK-guard-copy-live.md). Not a pytest file.

Usage: python tests/live/guard_copy_live.py STEP docker|podman     STEP: check sync end kept case ctrlc gone
Every check prints PASS or FAIL; the exit code is 1 when one failed. It works in temporary workspaces."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "rex_tools"), str(ROOT / "rexlib"), str(ROOT / "rex_mcp")]

from ai_runtime_rex.core.config import Config  # noqa: E402
from rex_tools.guard import GuardClient, copyend, copypull, copyvol, sync as syncmod  # noqa: E402

FAILED: list[str] = []


def check(ok: bool, label: str, detail: object = "") -> None:
    print("PASS" if ok else "FAIL", label, "" if ok else detail, flush=True)
    if not ok:
        FAILED.append(label)


def workspace(**files: str) -> Path:
    ws = Path(tempfile.mkdtemp(prefix="rex-live-"))
    for name, text in files.items():
        path = ws / name.replace("__", "/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return ws


def start(engine: str, ws: Path, **settings: object):
    client = GuardClient.from_config(Config({"docker_guard": {"engine": engine, "workspace_mount": str(ws)}}))
    client.start()
    session = client.copy_session
    session.settings = replace(session.settings, **settings)
    return client, session


def inside(client, command: str) -> str:
    return client.bash_exec(command)["stdout"]


def volumes(engine: str) -> list[str]:
    return copyvol.list_volumes(engine) or []


def step_check(engine: str) -> None:
    ws = workspace(a="one\n")
    client, session = start(engine, ws)
    check(inside(client, "cat a") == "one\n", "the workspace is in the container")
    session.close(client)
    check(session.volume not in volumes(engine), "a clean end removes the volume", volumes(engine))


def step_sync(engine: str) -> None:
    ws = workspace(a="one\n", d__one="one\n", v2__keep="USER\n")
    client, session = start(engine, ws, sync_max_file_bytes=10)
    (ws / "a").unlink()
    (ws / "a").mkdir()
    (ws / "a/inner").write_text("inner\n")
    shutil.rmtree(ws / "d")
    (ws / "d").write_text("a file\n")
    report = session.sync(client)
    check(not report.notes and inside(client, "cat a/inner d") == "inner\na file\n", "file <-> folder", report.format())

    real = copypull.fill_volume

    def fill_then_fail(*args):
        real(*args)
        raise copyvol.CopyError("simulated error after the extract")

    (ws / "n").write_text("new\n")
    copypull.fill_volume = fill_then_fail
    session.sync(client)
    copypull.fill_volume = real
    (ws / "n").unlink()
    session.sync(client)
    check(not (ws / "n").exists(), "a broken push does not bring a deleted file back")

    inside(client, "ln -s v2 current")
    session.sync(client)
    (ws / "current").mkdir()
    (ws / "current/x").write_text("x\n")
    for _ in range(3):
        session.sync(client)
    check((ws / "v2/keep").exists(), "a link in the container empties nothing on the host")

    inside(client, "printf 'AGENTAGENTAGENT' > big")
    report = session.sync(client, lambda *a: True)
    check((ws / "big").is_file() and (ws / "big").read_text() == "AGENTAGENTAGENT", "approved big file", report.format())
    session.close(client)


def step_end(engine: str) -> None:
    ws = workspace(**{f"f{i}": "u" for i in range(30)})
    client, session = start(engine, ws, sync_max_file_bytes=10, sync_max_deletes=2)
    inside(client, "rm f*; echo AGENT > r.py; printf 'AGENTAGENTAGENT' > big")
    report = session.close(client)
    held = session.state_dir / "held"
    check((held / "r.py").is_file() and (held / "big").is_file(), "held bulk and big file saved", report.format())
    check((held / "DELETIONS-NOT-APPLIED.txt").is_file() and (ws / "f0").exists(), "deletions listed, not applied")
    check(session.volume not in volumes(engine), "the volume is removed once all is saved", volumes(engine))


def step_kept(engine: str) -> None:
    ws = workspace(a="one\n")
    client, session = start(engine, ws)
    inside(client, "echo AGENT > result")

    def broken(limit):
        raise RuntimeError("simulated: the last sync fails")

    client.ws_changes = broken
    session.close(client)
    marks = copyend.kept_volumes(session.state_dir)
    check(session.volume in marks and session.volume in volumes(engine), "the volume is kept", volumes(engine))
    message = copyend.kept_message(engine, session.image, session.state_dir, session.volume, "test")
    command = next(line.split("copy the files out: ", 1)[1] for line in message.splitlines() if "copy the files" in line)
    done = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=120)
    tar = session.state_dir.parent.parent / f"{session.volume}.tar"
    names = tarfile.open(tar).getnames() if done.returncode == 0 and tar.is_file() else []
    check(any(n.endswith("result") for n in names), "the printed command copies the files out", done.stderr)
    copyvol.sweep_stale(engine, lambda pid: pid != os.getpid() and copyvol.pid_alive(pid), marks)
    check(session.volume in volumes(engine), "the sweep leaves it", volumes(engine))
    for name in (session.volume, session.state_volume):
        check(copyvol.remove_volume(engine, name), f"remove {name}")
    copyend.unmark(session.state_dir, session.volume)
    tar.unlink(missing_ok=True)


def step_case(engine: str) -> None:
    ws = workspace(Dir__w="USER\n")
    client, session = start(engine, ws)
    os.rename(ws / "Dir", ws / "tmpd")
    os.rename(ws / "tmpd", ws / "dir")
    for _ in range(3):
        report = session.sync(client)
    check((ws / "dir/w").is_file(), "a folder renamed in letter case keeps its file", report.format())
    check(inside(client, "cat dir/w") == "USER\n", "and the copy has it under the new name")
    session.close(client)


def step_ctrlc(engine: str) -> None:
    """Needs a person: press Ctrl+C when asked."""
    ws = workspace(a="one\n")
    client, session = start(engine, ws)
    inside(client, "echo AGENT > result")
    real = syncmod.fetch_files

    def slow(*args):
        print("PRESS Ctrl+C NOW", flush=True)
        time.sleep(60)
        return real(*args)

    syncmod.fetch_files = slow
    try:
        session.close(client)
        check(False, "Ctrl+C arrived")
    except KeyboardInterrupt:
        check(session.volume in volumes(engine), "Ctrl+C keeps the volume", volumes(engine))
    print(f"then: `{engine} ps` must show no guard container; remove with `{engine} volume rm "
          f"{session.volume} {session.state_volume}`")


def step_gone(engine: str) -> None:
    """Needs a person: stop and start the engine when asked."""
    ws = workspace(a="one\n")
    client, session = start(engine, ws)
    inside(client, "echo AGENT > result")
    input("Stop the engine now, then press Enter: ")
    session.close(client)
    input("Start the engine again, then press Enter: ")
    check(session.volume in volumes(engine), "a lost engine keeps the volume", volumes(engine))
    print(f"remove with `{engine} volume rm {session.volume} {session.state_volume}`")


def main() -> int:
    steps = {name[5:]: value for name, value in globals().items() if name.startswith("step_")}
    if len(sys.argv) != 3 or sys.argv[1] not in steps:
        print(__doc__)
        return 2
    steps[sys.argv[1]](sys.argv[2])
    print("RESULT:", f"{len(FAILED)} FAIL" if FAILED else "all PASS")
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(main())
