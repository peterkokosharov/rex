#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
"""Portable install of ai-rex into ONE folder; delete the folder to uninstall. Python standard library only.

    python scripts/install_ai_rex.py DEST [--shell S]   install (or update) into DEST
    python scripts/install_ai_rex.py --uninstall DEST   delete DEST (only if it holds an ai-rex install)
    options used by install.sh (Linux / macOS / BSD):
      --bin-dir DIR   also write the small wrappers DIR/ai-rex and DIR/rex (a file there this installer did not make
                      is renamed to NAME.before-install, never deleted); --uninstall --bin-dir DIR removes them again
      --no-discover   skip the last step, `rex auto` (scan this machine into DEST/state/inventory.db; never fatal,
                      120 s at most)
      --check         after the install: ai-rex --show-config, a reachability probe of the configured endpoint and
                      the Docker guard image (only when docker is present); it never fails the install
    Windows: --path adds DEST to the user PATH without asking, --no-path never; default: one [Y/n] question (no
    terminal: no change). See winpath.py; uninstall takes off only the entry the installer added.

Settings: DEST/rex.config.example is always refreshed; DEST/rex.config is created from it only when missing (an
existing rex.config is never overwritten). ai-rex reads DEST/rex.config at start (see rex.config.example).

Windows: a new install records the shell for commands in DEST/rex.config ([tools] shell, shell_path): Git Bash
when found (no question); otherwise it asks once (1 PowerShell, 2 cmd). --shell git-bash|powershell|cmd answers
it; without a terminal the answer is PowerShell. An update keeps the shell already set in rex.config;
DEST/install.cmd records it again. Older installs' DEST/ai-rex.json is still read as a fallback.

Linux, macOS, BSD: a new install records the login shell ($SHELL) in DEST/rex.config [tools] the same way (see
ai_runtime_rex.runtime.shellsetup.setup_posix); an update keeps the shell already set.

DEST holds two launchers: ai-rex (the engine) and rex (rex rt = ai-rex, rex cli, rex doctor, rex help), .cmd on
Windows. Nothing outside DEST is touched except the user PATH entry (Windows, see above) and the wrapper files
--bin-dir asks for (kept in DEST/.ai-rex-wrapper so uninstall.sh removes them too). DEST also gets uninstall.cmd
and uninstall.sh.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

ROOT = Path(__file__).resolve().parents[1]
MARKER = ".ai-rex-install"
MIN_PYTHON = (3, 12)  # the one Python floor; tests/test_python_floor.py keeps every file equal to it
WRAPPER_TAG = "# ai-rex wrapper for "
WRAPPER_RECORD = ".ai-rex-wrapper"
PACKAGES = ("ai_runtime_rex", "runtime")  # code under DEST/lib
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info")


def _load(name: str) -> Any:
    """Helper modules next to this file (install_templates, kikolib_wheel, winpath, install_check, pyvision_local,
    install_man), loaded by path ("python -I" leaves it off sys.path)."""
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


_templates, kikolib_wheel, winpath = _load("install_templates"), _load("kikolib_wheel"), _load("winpath")
_check, pyvision_local, install_man = _load("install_check"), _load("pyvision_local"), _load("install_man")
_disc = _load("install_discover")
legacy_config_note = _disc.legacy_config_note
GUARD_IMAGE, OLD_GUARD_IMAGES = _check.GUARD_IMAGE, _check.OLD_GUARD_IMAGES
health_url, probe, guard_status, post_check = _check.health_url, _check.probe, _check.guard_status, _check.post_check
CMD, SH, INSTALL_CMD = _templates.CMD, _templates.SH, _templates.INSTALL_CMD
UNINSTALL_CMD, UNINSTALL_SH = _templates.UNINSTALL_CMD, _templates.UNINSTALL_SH


CONFIG = "rex.config"
EXAMPLE = "rex.config.example"


def install_config(dest: Path) -> bool:
    """Refresh DEST/rex.config.example; create DEST/rex.config from it only when missing. True = created now."""
    example = ROOT / EXAMPLE
    if not example.is_file():
        return False
    shutil.copyfile(example, dest / EXAMPLE)
    target = dest / CONFIG
    if target.exists():
        return False
    try:
        with open(target, "xb") as fh:  # exclusive create: never overwrite, even in a race
            fh.write(example.read_bytes())
    except FileExistsError:
        return False
    return True


def install(dest: Path) -> Path:
    dest = dest.resolve()
    if dest.exists() and not dest.is_dir():
        raise SystemExit(f"refusing: {dest} is not a folder")
    if dest.exists() and any(dest.iterdir()) and not (dest / MARKER).exists():
        raise SystemExit(f"refusing: {dest} is not empty and not an ai-rex install (an older one? choose another "
                         "folder, or answer y to the old-trace question / run uninstall.sh --legacy-only)")
    lib = dest / "lib"
    shutil.rmtree(lib, ignore_errors=True)
    lib.mkdir(parents=True)
    for pkg in (*PACKAGES, "rexlib/rexlib", "rex_mcp/rex_mcp"):  # rexlib -> lib/rexlib, rex_mcp -> lib/rex_mcp
        shutil.copytree(ROOT / pkg, lib / Path(pkg).name, ignore=IGNORE)
    _disc.copy_inventory(ROOT, lib, IGNORE)  # machine-inventory (pinned, unmodified) -> lib/inventory
    for source in (kikolib_wheel, pyvision_local):  # lib/kikolib, lib/py_vision_free
        source.extract(lib)
    for name, text in (("ai-rex.cmd", CMD), ("rex.cmd", _templates.REX_CMD), ("uninstall.cmd", UNINSTALL_CMD),
                       ("install.cmd", INSTALL_CMD)):
        (dest / name).write_bytes(text.replace("\n", "\r\n").encode())
    shutil.copyfile(Path(__file__).with_name("winpath.py"), dest / "winpath.py")  # for DEST/uninstall.cmd
    for name, text in (("ai-rex", SH), ("rex", _templates.REX_SH), ("uninstall.sh", UNINSTALL_SH)):
        path = dest / name
        path.write_bytes(text.encode())
        path.chmod(0o755)
    for doc in ("LICENSE", "docs/AI-REX.md"):
        if (ROOT / doc).exists():
            shutil.copy2(ROOT / doc, dest / Path(doc).name)
    (dest / MARKER).write_text("ai-rex portable install\n", encoding="utf-8")
    install_config(dest)
    return dest / ("ai-rex.cmd" if sys.platform == "win32" else "ai-rex")


def uninstall(dest: Path, bin_dir: Optional[Path] = None, env: Any = None) -> list[Path]:
    """Delete DEST (it must hold the marker), the wrappers that point to it and the user PATH entry the install
    added (ENV: the PATH layer, default the real HKCU one). Returns the removed wrappers."""
    dest = dest.resolve()
    if not (dest / MARKER).exists():
        raise SystemExit(f"refusing: {dest} holds no ai-rex install ({MARKER} missing)")
    if (dest / winpath.RECORD).is_file():
        gone = winpath.remove(dest, env or winpath.UserEnvironment())
        if gone:
            print(f"removed {gone} from the user PATH")
    removed = remove_wrapper(dest, bin_dir) + install_man.remove(dest)
    shutil.rmtree(dest)
    return removed


# ------------------------------------------------------------------ Linux / macOS / BSD wrapper

def wrapper_text(dest: Path, name: str = "ai-rex") -> str:
    """The wrapper in the bin folder: one exec of DEST/NAME (a symlink would break the launcher's own folder)."""
    return ("#!/bin/sh\n"
            f"{WRAPPER_TAG}{dest}\n"
            f"# Made by install.sh. Uninstall: {dest}/uninstall.sh (removes this file too).\n"
            f'exec {shlex.quote(str(dest / name))} "$@"\n')


def wrapper_target(path: Path) -> Optional[str]:
    """The install folder a wrapper made by this installer points to, or None (not ours / unreadable)."""
    try:
        if path.is_symlink() or not path.is_file():
            return None
        with open(path, encoding="utf-8", errors="replace") as fh:
            head = [fh.readline() for _ in range(3)]
    except OSError:
        return None
    for line in head:
        if line.startswith(WRAPPER_TAG):
            return line[len(WRAPPER_TAG):].rstrip("\n")
    return None


def _free_backup(path: Path) -> Path:
    candidate = path.with_name(path.name + ".before-install")
    n = 2
    while candidate.exists() or candidate.is_symlink():
        candidate = path.with_name(f"{path.name}.before-install.{n}")
        n += 1
    return candidate


def install_wrapper(dest: Path, bin_dir: Path, out: Any = None, name: str = "ai-rex") -> Path:
    """Write BIN_DIR/NAME for DEST/NAME. A file there that this installer did not make is renamed, never deleted.
    DEST/.ai-rex-wrapper lists every wrapper written (one path per line)."""
    out = out or sys.stdout
    dest = dest.resolve()
    if any(c in str(dest) for c in "\r\n"):
        raise SystemExit(f"refusing: the install path {str(dest)!r} contains a line break")
    bin_dir = bin_dir.expanduser()
    bin_dir.mkdir(parents=True, exist_ok=True)
    target = bin_dir / name
    if (target.exists() or target.is_symlink()) and wrapper_target(target) is None:
        backup = _free_backup(target)
        os.replace(target, backup)
        print(f"wrapper:   {target} was not made by this installer; kept it as {backup}", file=out)
    tmp = target.with_name(f".{name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(wrapper_text(dest, name))
    tmp.chmod(0o755)
    os.replace(tmp, target)
    lines = [p for p in _recorded(dest) if p != str(target.absolute())] + [str(target.absolute())]
    with open(dest / WRAPPER_RECORD, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("".join(f"{line}\n" for line in lines))
    return target


def _recorded(dest: Path) -> list[str]:
    record = dest / WRAPPER_RECORD
    text = record.read_text(encoding="utf-8") if record.is_file() else ""
    return [line.strip() for line in text.splitlines() if line.strip()]


def remove_wrapper(dest: Path, bin_dir: Optional[Path] = None) -> list[Path]:
    """Remove the recorded wrappers and BIN_DIR/ai-rex, BIN_DIR/rex when they are ours AND point to DEST."""
    candidates = [Path(line) for line in _recorded(dest)]
    if bin_dir is not None:
        candidates += [bin_dir.expanduser() / "ai-rex", bin_dir.expanduser() / "rex"]
    removed: list[Path] = []
    for path in candidates:
        if path not in removed and wrapper_target(path) == str(dest):
            path.unlink()
            removed.append(path)
    return removed


def path_hint(bin_dir: Path, environ: Optional[Mapping[str, str]] = None, home: Optional[Path] = None,
              platform: Optional[str] = None) -> Optional[str]:
    """None when BIN_DIR is on PATH, else the exact line to add and the file to add it to."""
    env = os.environ if environ is None else environ
    home = Path(env.get("HOME") or Path.home()) if home is None else home
    platform = platform or sys.platform
    want = os.path.normpath(str(bin_dir.expanduser()))
    for entry in (env.get("PATH") or "").split(os.pathsep):
        if entry and os.path.normpath(os.path.expanduser(entry)) == want:
            return None
    try:
        shown = "$HOME/" + Path(want).relative_to(home).as_posix()
    except ValueError:
        shown = want
    shell = os.path.basename(env.get("SHELL") or "sh")
    if shell == "fish":
        return (f"{want} is not on PATH. Run once, then open a new terminal:\n"
                f"             fish_add_path {shlex.quote(want)}")
    rcs = {"zsh": "~/.zshrc", "bash": "~/.bash_profile" if platform == "darwin" else "~/.bashrc"}
    rc = rcs.get(shell, "~/.profile")
    return (f"{want} is not on PATH. Add this line to {rc}, then open a new terminal:\n"
            f'             export PATH="{shown}:$PATH"\n'
            "           (Linux Mint and Ubuntu add ~/.local/bin by themselves at the next login once it exists.)")


# ------------------------------------------------------------------ traces of older installs

# Folders older ai-rex versions (or a hand-made setup) wrote; relative to the home folder.
LEGACY_DIRS = (".config/ai-rex", ".cache/ai-rex", ".local/share/ai-rex", ".local/state/ai-rex", ".ai-rex")
# Generic older names: listed, never removed (they may belong to another program).
LIST_ONLY_DIRS = (".config/runtime",)
LEGACY_WRAPPERS = (".local/bin/ai-rex", ".local/bin/ai-rex-acp", ".local/bin/rx")
# A small script is an ai-rex wrapper when it holds one of these (hand-made wrappers of the old master did).
_WRAPPER_SIGNS = ("-m runtime", "ai-rex", "ai_rex", "ai_runtime_rex", "runtimelib", "-m rex")


class Trace:
    """One path an older install left behind. ``remove``: True = removed after the confirmation."""

    def __init__(self, path: Any, what: str, remove: bool, kind: str = "path") -> None:  # str for an image
        self.path, self.what, self.remove, self.kind = path, what, remove, kind

    def __repr__(self) -> str:  # for test messages
        return f"Trace({str(self.path)!r}, remove={self.remove})"


def _is_old_wrapper(path: Path) -> bool:
    """A symlink whose target names ai-rex / rex, or a small '#!' script that runs ai-rex."""
    if path.is_symlink():
        try:
            target = os.readlink(path)
        except OSError:
            return False
        return any(s in target for s in ("ai-rex", "ai_rex", "/rex/", "runtime"))
    try:
        if not path.is_file() or path.stat().st_size > 8192:
            return False
        data = path.read_bytes()
    except OSError:
        return False
    if not data.startswith(b"#!") or b"\0" in data:
        return False
    text = data.decode("utf-8", errors="replace")
    return any(sign in text for sign in _WRAPPER_SIGNS)


def _same(a: Path, b: Optional[Path]) -> bool:
    if b is None:
        return False
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except OSError:
        return False


def _summary(folder: Path) -> str:
    try:
        files = [p for p in folder.rglob("*") if p.is_file()]
    except OSError:
        return "folder"
    names = sorted({p.name for p in files if p.parent == folder})[:4]
    return f"folder, {len(files)} file(s)" + (f": {', '.join(names)}" if names else "")


def find_legacy(home: Optional[Path] = None, current: Optional[Path] = None, *, images: bool = True,
                current_image: bool = False, which: Callable[[str], Any] = shutil.which,
                run: Callable[..., Any] = subprocess.run) -> list[Trace]:
    """Traces of older or other ai-rex installs under HOME. ``current``: the install being made or updated (never
    a trace). Docker images are only listed (``current_image``: also list ai-rex-guard:latest, for uninstall)."""
    home = Path.home() if home is None else Path(home)
    current = current.resolve() if current is not None else None
    found = _legacy_dir_traces(home, current)
    found += [Trace(home / rel, "older config folder name; may belong to another program, check by hand", False)
              for rel in LIST_ONLY_DIRS if (home / rel).is_dir()]
    found += _legacy_wrapper_traces(home, current)
    if images and which(engine := _check.guard_engine()):
        found += _image_traces(((GUARD_IMAGE,) if current_image else ()) + OLD_GUARD_IMAGES, run, engine)
    return found


def _legacy_dir_traces(home: Path, current: Optional[Path]) -> list[Trace]:
    found: list[Trace] = []
    for rel in LEGACY_DIRS:
        path = home / rel
        if not (path.exists() or path.is_symlink()) or _same(path, current):
            continue
        if path.is_symlink() or not path.is_dir():
            found.append(Trace(path, "link or file where an ai-rex folder used to be", True))
        elif (path / MARKER).is_file():
            found.append(Trace(path, "another ai-rex install (folder and its wrapper)", True, "install"))
        else:
            found.append(Trace(path, _summary(path), True))
    return found


def _legacy_wrapper_traces(home: Path, current: Optional[Path]) -> list[Trace]:
    found: list[Trace] = []
    for rel in LEGACY_WRAPPERS:
        path = home / rel
        if not (path.exists() or path.is_symlink()):
            continue
        target = wrapper_target(path)
        if target is not None:
            if current is not None and target == str(current):
                continue
            state = "missing" if not Path(target).is_dir() else "another install"
            found.append(Trace(path, f"wrapper of this installer for {target} ({state})", True))
        elif _is_old_wrapper(path):
            found.append(Trace(path, "older or hand-made ai-rex wrapper", True))
        else:
            found.append(Trace(path, "not recognised as an ai-rex wrapper; left alone", False))
    return found


def _image_traces(names: tuple[str, ...], run: Callable[..., Any], engine: str = "docker") -> list[Trace]:
    """Guard images that exist locally in ``engine`` (only listed; the first engine failure ends the check)."""
    found: list[Trace] = []
    for name in names:
        try:
            r = run([engine, "image", "inspect", name], stdin=subprocess.DEVNULL, capture_output=True,
                    text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            break
        if r.returncode == 0:
            found.append(Trace(name, f"{engine} image (never removed automatically: {engine} image rm {name})",
                               False, "image"))
    return found


def remove_trace(trace: Trace) -> None:
    path = trace.path
    if trace.kind == "install":
        uninstall(path)
    elif path.is_symlink() or not path.is_dir():
        path.unlink()
    else:
        shutil.rmtree(path)


def clean_legacy(mode: str, home: Optional[Path] = None, current: Optional[Path] = None, out: Any = None,
                 ask: Callable[[str], str] = input, interactive: Optional[bool] = None, **find: Any) -> list[Path]:
    """List the traces; remove the removable ones after ONE y/N question (default N). ``mode``: ask | yes | list.
    Returns the removed paths. Without a terminal, ``ask`` removes nothing."""
    out = out or sys.stdout
    traces = find_legacy(home, current, **find)
    if not traces:
        print("old traces: none found", file=out)
        return []
    print("old traces of ai-rex found:", file=out)
    for t in traces:
        print(f"  [{'remove' if t.remove else 'keep  '}] {t.path}  ({t.what})", file=out)
    removable = [t for t in traces if t.remove]
    if not removable or mode == "list":
        return []
    if mode != "yes" and not _confirmed(len(removable), out, ask, interactive):
        return []
    removed = []
    for t in removable:
        try:
            remove_trace(t)
            removed.append(t.path)
            print(f"  removed {t.path}", file=out)
        except (OSError, SystemExit) as exc:  # NOSONAR S5754 - remove_trace refuses by SystemExit; one failure must not stop the other removals
            print(f"  could not remove {t.path}: {exc}", file=out)
    return removed


def _confirmed(count: int, out: Any, ask: Callable[[str], str], interactive: Optional[bool]) -> bool:
    """One y/N question (default N); without a terminal nothing is removed."""
    if interactive is None:
        # both ends: on Windows the NUL device counts as a terminal for isatty()
        interactive = bool(sys.stdin and sys.stdin.isatty() and sys.stdout and sys.stdout.isatty())
    if not interactive:
        print("old traces: not removed (no terminal to ask; run uninstall.sh --legacy-only --yes)", file=out)
        return False
    try:
        answer = ask(f"Remove the {count} item(s) marked [remove]? [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer not in ("y", "yes"):
        print("old traces: kept", file=out)
        return False
    return True


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dest", type=Path)
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--shell", choices=("git-bash", "powershell", "cmd"), default=None,
                    help="Windows: record this shell without asking (default: Git Bash if found, else ask; "
                         "PowerShell when nobody can answer)")
    ap.add_argument("--bin-dir", type=Path, default=None,
                    help="also write the wrapper BIN_DIR/ai-rex (install.sh passes ~/.local/bin)")
    ap.add_argument("--check", action="store_true",
                    help="after installing: --show-config, endpoint probe, Docker guard image (never fails)")
    ap.add_argument("--legacy", choices=("off", "list", "ask", "yes"), default="off",
                    help="traces of older installs in the home folder: list them, remove after one y/N question "
                         "(ask), or remove without asking (yes); docker images are only listed")
    ap.add_argument("--no-discover", action="store_true", help="do not run `rex auto` (machine scan) at the end")
    ap.add_argument("--path", dest="path", action="store_const", const="yes", default="ask",
                    help="Windows: add DEST to the user PATH without asking (default: ask once)")
    ap.add_argument("--no-path", dest="path", action="store_const", const="no", help="Windows: never change PATH")
    ap.add_argument("--legacy-only", action="store_true",
                    help="with --uninstall: leave DEST alone, only handle the old traces")
    return ap


def main() -> int:  # NOSONAR S3516 - exit-code protocol; failures leave through SystemExit
    args = _parser().parse_args()
    if sys.version_info < MIN_PYTHON:
        raise SystemExit(f"ai-rex needs Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer; this is "
                         f"{sys.version.split()[0]} ({sys.executable})")
    if args.uninstall:
        _main_uninstall(args)
    else:
        _main_install(args)
    return 0


def _main_uninstall(args: argparse.Namespace) -> None:
    dest = args.dest.resolve()
    if not args.legacy_only:
        if (dest / MARKER).exists() or args.legacy == "off":
            for path in uninstall(args.dest, args.bin_dir):
                print(f"removed {path}")
            print(f"removed {dest}")
        else:
            print(f"no current ai-rex install in {dest}")
    if args.legacy != "off":
        clean_legacy(args.legacy, current=None, current_image=True)


def _main_install(args: argparse.Namespace) -> None:
    if args.legacy != "off":
        clean_legacy(args.legacy, current=args.dest)
    had_config = (args.dest.resolve() / CONFIG).exists()
    launcher = install(args.dest)
    created = not had_config and (args.dest.resolve() / CONFIG).exists()
    print(f"installed into {args.dest.resolve()}")
    config = args.dest.resolve() / CONFIG
    print(f"settings:  {config} ({'created from ' + EXAMPLE if created else 'kept as it was'})")
    sys.path.insert(0, str(ROOT))
    if sys.platform == "win32":
        from ai_runtime_rex.runtime.shellsetup import setup
        setup(args.dest.resolve(), args.shell, keep_existing=not created and args.shell is None)
    else:
        from ai_runtime_rex.runtime.shellsetup import setup_posix
        setup_posix(args.dest.resolve(), keep_existing=not created)
    wrapper = install_wrapper(args.dest, args.bin_dir) if args.bin_dir is not None else None
    if args.bin_dir is not None:
        install_wrapper(args.dest, args.bin_dir, name="rex")
    install_man.install(ROOT, args.dest.resolve(), args.bin_dir)
    _print_run_hints(args, launcher, wrapper)
    if sys.platform == "win32":
        winpath.setup_or_report(args.dest.resolve(), args.path)
    note = legacy_config_note()
    if note:
        print(note)
    if not args.no_discover and not os.environ.get("AI_REX_NO_DISCOVER"):  # the env switch is for the test suite
        print("scan:      " + _disc.discover(args.dest.resolve()))
    if args.check:
        post_check(wrapper if wrapper is not None and sys.platform != "win32" else launcher)


def _print_run_hints(args: argparse.Namespace, launcher: Path, wrapper: Optional[Path]) -> None:
    if wrapper is not None:
        hint = path_hint(args.bin_dir)
        print(f"wrapper:   {wrapper}")
        print(f"run:       {launcher}" if hint else f"run:       ai-rex, rex rt, rex doctor   ({launcher})")
        if hint:
            print(f"PATH:      {hint}")
        print(f"uninstall: {args.dest.resolve() / 'uninstall.sh'}   (removes the folder and the wrappers)")
    else:
        print(f"run:       {launcher}   and {launcher.with_name(launcher.name.replace('ai-rex', 'rex'))} "
              "(rex rt = ai-rex, rex doctor)")
        script = "uninstall.cmd" if sys.platform == "win32" else "uninstall.sh"
        print(f"uninstall: run {args.dest.resolve() / script}   (removes the folder and a PATH entry it added)")


if __name__ == "__main__":
    raise SystemExit(main())
