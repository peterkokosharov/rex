#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
"""Portable install of ai-rex into ONE folder; delete the folder to uninstall. Python standard library only.

    python scripts/install_ai_rex.py DEST [--shell S]   install (or update) into DEST
    python scripts/install_ai_rex.py --uninstall DEST   delete DEST (only if it holds an ai-rex install)
    options used by install.sh (Linux / macOS / BSD):
      --bin-dir DIR   also write the small wrapper DIR/ai-rex (a DIR/ai-rex this installer did not make is renamed
                      to ai-rex.before-install, never deleted); --uninstall --bin-dir DIR removes it again
      --check         after the install: ai-rex --show-config, a reachability probe of the configured endpoint and
                      the Docker guard image (only when docker is present); it never fails the install

Settings: DEST/rex.config.example is always refreshed; DEST/rex.config is created from it only when missing (an
existing rex.config is never overwritten). ai-rex reads DEST/rex.config at start (see rex.config.example).

Windows: a new install records the shell for commands in DEST/rex.config ([tools] shell, shell_path): Git Bash
when found (no question); otherwise it asks once (1 PowerShell, 2 cmd). --shell git-bash|powershell|cmd answers
it; without a terminal the answer is PowerShell. An update keeps the shell already set in rex.config;
DEST/install.cmd records it again. Older installs' DEST/ai-rex.json is still read as a fallback.

Linux, macOS, BSD: a new install records the login shell ($SHELL) in DEST/rex.config [tools] the same way (see
ai_runtime_rex.runtime.shellsetup.setup_posix); an update keeps the shell already set.

Nothing outside DEST is touched (no PATH change, no registry, no shortcut, no file in the home folder) except the
one wrapper file --bin-dir asks for; its path is kept in DEST/.ai-rex-wrapper so uninstall.sh removes it too. The
install prints the full launcher path (DEST\\ai-rex.cmd on Windows, DEST/ai-rex elsewhere). DEST also gets
uninstall.cmd and uninstall.sh.
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

ROOT = Path(__file__).resolve().parents[1]
MARKER = ".ai-rex-install"
MIN_PYTHON = (3, 11)  # = requires-python in pyproject.toml and MIN_MINOR in install.sh (a test keeps them equal)
WRAPPER_TAG = "# ai-rex wrapper for "
WRAPPER_RECORD = ".ai-rex-wrapper"
GUARD_IMAGE = "ai-rex-guard:latest"
OLD_GUARD_IMAGES = ("rex-guard:latest", "runtime/guard:latest")  # tags that older checkouts built
PACKAGES = ("ai_runtime_rex", "runtime", "runtimelib")  # code under DEST/lib
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info")

CMD = """@echo off
REM ai-rex launcher (portable install). Uses "py -3" if present, else "python". No PATH change needed.
setlocal
REM No trailing ";": an empty PYTHONPATH entry would put the current directory on sys.path.
set "AIREX_PP=%~dp0lib"
if defined PYTHONPATH set "AIREX_PP=%AIREX_PP%;%PYTHONPATH%"
set "PYTHONPATH=%AIREX_PP%"
set "AIREX_PP="
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% -P -m runtime %*
exit /b %ERRORLEVEL%
"""
SH = """#!/bin/sh
# ai-rex launcher (portable install). No PATH change needed.
here="$(cd "$(dirname "$0")" && pwd)"
PYTHONPATH="$here/lib${PYTHONPATH:+:$PYTHONPATH}" exec python3 -P -m runtime "$@"
"""
UNINSTALL_CMD = """@echo off
REM Removes this ai-rex install: deletes the folder this file is in.
REM No ( ) blocks and the path only ever inside quotes: a folder name with ) & %% ^ ! must not break it.
REM The child cmd expands %%AIREX_DIR%% itself (one pass, inside quotes), so the path is never re-parsed.
setlocal DisableDelayedExpansion
set "AIREX_DIR=%~dp0"
if not exist "%AIREX_DIR%.ai-rex-install" goto refuse
echo Deleting "%AIREX_DIR%"
cd /d "%AIREX_DIR%.."
start "" /b cmd /d /v:off /c "ping -n 2 127.0.0.1 >nul & rd /s /q "%%AIREX_DIR%%""
exit /b 0
:refuse
echo refusing: "%AIREX_DIR%" holds no ai-rex install
exit /b 1
"""
INSTALL_CMD = """@echo off
REM Detects and records again the shell ai-rex uses for commands ([tools] in DEST\\rex.config). Option: --shell git-bash, powershell or cmd
setlocal
set "PYTHONPATH=%~dp0lib"
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% -P -m ai_runtime_rex.runtime.shellsetup "%~dp0." %*
exit /b %ERRORLEVEL%
"""
UNINSTALL_SH = """#!/bin/sh
# Removes this ai-rex install: the wrapper install.sh made (only while it still points here), then this folder.
here="$(cd "$(dirname "$0")" && pwd -P)"
[ -f "$here/.ai-rex-install" ] || { echo "refusing: $here holds no ai-rex install" >&2; exit 1; }
if [ -f "$here/.ai-rex-wrapper" ]; then
    wrapper="$(head -n 1 "$here/.ai-rex-wrapper")"
    if [ -f "$wrapper" ] && grep -F -x -q "# ai-rex wrapper for $here" "$wrapper"; then
        rm -f "$wrapper" && echo "Removed $wrapper"
    fi
fi
echo "Deleting $here"
cd / && rm -rf "$here"
"""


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
    if lib.exists():
        shutil.rmtree(lib)
    lib.mkdir(parents=True)
    for pkg in PACKAGES:
        shutil.copytree(ROOT / pkg, lib / pkg, ignore=IGNORE)
    shutil.copytree(ROOT / "vendor" / "kikolib", lib / "vendor" / "kikolib", ignore=IGNORE)
    for name, text in (("ai-rex.cmd", CMD), ("uninstall.cmd", UNINSTALL_CMD), ("install.cmd", INSTALL_CMD)):
        (dest / name).write_bytes(text.replace("\n", "\r\n").encode())
    for name, text in (("ai-rex", SH), ("uninstall.sh", UNINSTALL_SH)):
        path = dest / name
        path.write_bytes(text.encode())
        path.chmod(0o755)
    for doc in ("LICENSE", "docs/AI-REX.md"):
        if (ROOT / doc).exists():
            shutil.copy2(ROOT / doc, dest / Path(doc).name)
    (dest / MARKER).write_text("ai-rex portable install\n", encoding="utf-8")
    install_config(dest)
    return dest / ("ai-rex.cmd" if sys.platform == "win32" else "ai-rex")


def uninstall(dest: Path, bin_dir: Optional[Path] = None) -> list[Path]:
    """Delete DEST (it must hold the marker) and the wrapper(s) that point to it. Returns the removed wrappers."""
    dest = dest.resolve()
    if not (dest / MARKER).exists():
        raise SystemExit(f"refusing: {dest} holds no ai-rex install ({MARKER} missing)")
    removed = remove_wrapper(dest, bin_dir)
    shutil.rmtree(dest)
    return removed


# ------------------------------------------------------------------ Linux / macOS / BSD wrapper

def wrapper_text(dest: Path) -> str:
    """The wrapper in the bin folder: one exec of DEST/ai-rex (a symlink would break the launcher's own folder)."""
    return ("#!/bin/sh\n"
            f"{WRAPPER_TAG}{dest}\n"
            f"# Made by install.sh. Uninstall: {dest}/uninstall.sh (removes this file too).\n"
            f'exec {shlex.quote(str(dest / "ai-rex"))} "$@"\n')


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


def install_wrapper(dest: Path, bin_dir: Path, out: Any = None) -> Path:
    """Write BIN_DIR/ai-rex for DEST. A file there that this installer did not make is renamed, never deleted."""
    out = out or sys.stdout
    dest = dest.resolve()
    if any(c in str(dest) for c in "\r\n"):
        raise SystemExit(f"refusing: the install path {str(dest)!r} contains a line break")
    bin_dir = bin_dir.expanduser()
    bin_dir.mkdir(parents=True, exist_ok=True)
    target = bin_dir / "ai-rex"
    if (target.exists() or target.is_symlink()) and wrapper_target(target) is None:
        backup = _free_backup(target)
        os.replace(target, backup)
        print(f"wrapper:   {target} was not made by this installer; kept it as {backup}", file=out)
    tmp = target.with_name(f".ai-rex.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(wrapper_text(dest))
    tmp.chmod(0o755)
    os.replace(tmp, target)
    with open(dest / WRAPPER_RECORD, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"{target.absolute()}\n")
    return target


def remove_wrapper(dest: Path, bin_dir: Optional[Path] = None) -> list[Path]:
    """Remove the recorded wrapper and BIN_DIR/ai-rex when they are ours AND point to DEST; nothing else."""
    candidates = []
    record_file = dest / WRAPPER_RECORD
    if record_file.is_file():
        line = record_file.read_text(encoding="utf-8").strip()
        if line:
            candidates.append(Path(line))
    if bin_dir is not None:
        candidates.append(bin_dir.expanduser() / "ai-rex")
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
    if shell == "zsh":
        rc = "~/.zshrc"
    elif shell == "bash":
        rc = "~/.bash_profile" if platform == "darwin" else "~/.bashrc"
    else:
        rc = "~/.profile"
    return (f"{want} is not on PATH. Add this line to {rc}, then open a new terminal:\n"
            f'             export PATH="{shown}:$PATH"\n'
            "           (Linux Mint and Ubuntu add ~/.local/bin by themselves at the next login once it exists.)")


def legacy_config_note(home: Optional[Path] = None) -> Optional[str]:
    """A note when the older ~/.config/ai-rex/config.yaml exists (plain ai-rex no longer reads it)."""
    home = Path.home() if home is None else home
    old = home / ".config" / "ai-rex" / "config.yaml"
    if not old.is_file():
        return None
    return (f"note:      {old} (older ai-rex) is NOT read by the REPL or one-shot; they read rex.config in the\n"
            "           install folder. Only --jsonl / --acp without --config still read the YAML file.")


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
    for rel in LIST_ONLY_DIRS:
        path = home / rel
        if path.is_dir():
            found.append(Trace(path, "older config folder name; may belong to another program, check by hand", False))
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
    if images and which("docker"):
        names = ((GUARD_IMAGE,) if current_image else ()) + OLD_GUARD_IMAGES
        for name in names:
            try:
                r = run(["docker", "image", "inspect", name], stdin=subprocess.DEVNULL, capture_output=True,
                        text=True, timeout=30)
            except (OSError, subprocess.SubprocessError):
                break
            if r.returncode == 0:
                found.append(Trace(name, f"docker image (never removed automatically: docker image rm {name})",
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
    if mode != "yes":
        if interactive is None:
            # both ends: on Windows the NUL device counts as a terminal for isatty()
            interactive = bool(sys.stdin and sys.stdin.isatty() and sys.stdout and sys.stdout.isatty())
        if not interactive:
            print("old traces: not removed (no terminal to ask; run uninstall.sh --legacy-only --yes)", file=out)
            return []
        try:
            answer = ask(f"Remove the {len(removable)} item(s) marked [remove]? [y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer not in ("y", "yes"):
            print("old traces: kept", file=out)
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


# ------------------------------------------------------------------ post-install check

def health_url(base_url: str) -> Optional[str]:
    """<scheme>://<host:port><path without /v1>/health for an http(s) base URL, else None."""
    from urllib.parse import urlsplit, urlunsplit
    try:
        u = urlsplit(base_url.strip())
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or not u.netloc:
        return None
    path = u.path.rstrip("/")
    if path.endswith("/v1"):
        path = path[:-3]
    return urlunsplit((u.scheme, u.netloc, path + "/health", "", ""))


def probe(base_url: str, timeout: float = 3.0) -> tuple[bool, str]:
    """(reachable, detail). Any HTTP answer, even 401 or 404, counts as reachable: a server is there."""
    import urllib.error
    import urllib.request
    from urllib.parse import urlsplit
    url = health_url(base_url)
    if url is None:
        return False, f"{base_url!r} is not an http(s) URL"
    host = (urlsplit(url).hostname or "").lower()
    local = host in ("localhost", "::1") or host.startswith("127.")
    opener = urllib.request.build_opener(*([urllib.request.ProxyHandler({})] if local else []))
    try:
        with opener.open(urllib.request.Request(url, method="GET"), timeout=timeout) as resp:
            return True, f"HTTP {resp.status} from {url}"
    except urllib.error.HTTPError as exc:
        return True, f"HTTP {exc.code} from {url}, the server answers"
    except (OSError, ValueError) as exc:
        return False, f"{url}: {getattr(exc, 'reason', exc)}"


_BASE_URL_ROW = re.compile(r"^\s*base_url\s+(\S+)", re.MULTILINE)


def guard_status(which: Callable[[str], Any] = shutil.which, run: Callable[..., Any] = subprocess.run) -> str:
    """One or two lines about the Docker guard image. Docker is optional."""
    if not which("docker"):
        return "guard:     docker not found (optional; only the guard sandbox needs it, see docs/guard-docker.md)"

    def inspect(name: str) -> tuple[bool, str]:
        try:
            r = run(["docker", "image", "inspect", name], stdin=subprocess.DEVNULL, capture_output=True,
                    text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)
        return r.returncode == 0, (r.stderr or "").strip()

    ok, err = inspect(GUARD_IMAGE)
    if ok:
        return f"guard:     docker image {GUARD_IMAGE} found"
    if "permission denied" in err.lower():
        return ("guard:     docker is installed but this user may not use it (permission denied); "
                "see docs/guard-docker.md step 2")
    build = f"docker build -t {GUARD_IMAGE} {shlex.quote(str(ROOT))}"
    for old in OLD_GUARD_IMAGES:
        if inspect(old)[0]:
            return (f"guard:     only the older image {old} found; ai-rex uses it until {GUARD_IMAGE} is built:\n"
                    f"             {build}")
    return f"guard:     docker image {GUARD_IMAGE} not built (optional). Build it with:\n             {build}"


def post_check(launcher: Path, out: Any = None, run: Callable[..., Any] = subprocess.run,
               prober: Callable[[str], tuple[bool, str]] = probe,
               guard: Optional[Callable[[], str]] = guard_status) -> bool:
    """Show the effective settings and probe the endpoint. Prints, never raises. True = endpoint reachable."""
    out = out or sys.stdout
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    print(f"check:     {launcher} --show-config", file=out)
    try:
        r = run([str(launcher), "--show-config"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                timeout=60, env=env)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"check:     could not run ai-rex: {exc}", file=out)
        return False
    for line in ((r.stdout or "") + (r.stderr or "")).rstrip().splitlines():
        print(f"           {line}", file=out)
    if r.returncode != 0:
        print(f"check:     ai-rex --show-config ended with exit code {r.returncode} (see above)", file=out)
    m = _BASE_URL_ROW.search(r.stdout or "")
    reachable = False
    if m is None:
        print("check:     no base_url in that output; the endpoint was not probed", file=out)
    else:
        reachable, detail = prober(m.group(1))
        if reachable:
            print(f"endpoint:  reachable ({detail})", file=out)
        else:
            print(f"endpoint:  NOT reachable ({detail})", file=out)
            print("           The install is fine; ai-rex needs the endpoint only to talk to a model. Start your\n"
                  "           backend (kiko listens on 127.0.0.1:4000) or pick another one in [backend] of rex.config.",
                  file=out)
    if guard is not None:
        print(guard(), file=out)
    return reachable


def main() -> int:  # NOSONAR S3516 - exit-code protocol; failures leave through SystemExit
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
    ap.add_argument("--legacy-only", action="store_true",
                    help="with --uninstall: leave DEST alone, only handle the old traces")
    args = ap.parse_args()
    if sys.version_info < MIN_PYTHON:
        raise SystemExit(f"ai-rex needs Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer; this is "
                         f"{sys.version.split()[0]} ({sys.executable})")
    if args.uninstall:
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
        return 0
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
    if wrapper is not None:
        hint = path_hint(args.bin_dir)
        print(f"wrapper:   {wrapper}")
        print(f"run:       {launcher}" if hint else f"run:       ai-rex   (same as {launcher})")
        if hint:
            print(f"PATH:      {hint}")
        print(f"uninstall: {args.dest.resolve() / 'uninstall.sh'}   (removes the folder and the wrapper)")
    else:
        print(f"run:       {launcher}")
        script = "uninstall.cmd" if sys.platform == "win32" else "uninstall.sh"
        print(f"uninstall: delete the folder, or run {args.dest.resolve() / script}")
    note = legacy_config_note()
    if note:
        print(note)
    if args.check:
        post_check(wrapper if wrapper is not None and sys.platform != "win32" else launcher)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
