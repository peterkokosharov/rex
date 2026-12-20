# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
"""The check after an install (``install_ai_rex.py --check``): ai-rex --show-config, a reachability probe of the
configured endpoint and the Docker guard image. It prints, never fails the install. Moved out of install_ai_rex.py
unchanged; that file loads this one by path and keeps the names.
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Optional

ROOT = Path(__file__).resolve().parents[1]
GUARD_IMAGE = "ai-rex-guard:latest"
OLD_GUARD_IMAGES = ("rex-guard:latest", "runtime/guard:latest")  # tags that older checkouts built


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


def guard_engine() -> str:
    """The configured guard engine (``docker_guard.engine``: docker, podman or a path); ``docker`` when unset.
    Uses the shared helper of the guard package, so this check and the guard agree."""
    added = str(ROOT) not in sys.path
    if added:
        sys.path.insert(0, str(ROOT))
    try:
        # ai_runtime_rex.core wires the host (config) of rex_tools; the package init puts <root>/rex_tools on the
        # path, so rex_tools is the real package and never an empty namespace folder.
        import ai_runtime_rex.core  # noqa: F401
        from rex_tools.guard.engine import configured_engine
        return configured_engine()
    except Exception:
        if getattr(sys.modules.get("rex_tools"), "__file__", 1) is None:  # never leave an empty namespace package
            del sys.modules["rex_tools"]
        return "docker"
    finally:
        if added:
            sys.path.remove(str(ROOT))


def guard_status(which: Callable[[str], Any] = shutil.which, run: Callable[..., Any] = subprocess.run,
                 engine: Optional[str] = None) -> str:
    """One or two lines about the guard image. The engine (docker, podman, a path) is optional."""
    engine = engine or guard_engine()
    name = os.path.basename(engine.replace("\\", "/")).lower().removesuffix(".exe") or "docker"
    found = os.path.isfile(engine) if ("/" in engine or "\\" in engine) else which(engine)
    if not found:
        return (f"guard:     {name} not found (optional; only the guard sandbox needs it, see docs/guard-docker.md)")

    def inspect(image: str) -> tuple[bool, str]:
        try:
            r = run([engine, "image", "inspect", image], stdin=subprocess.DEVNULL, capture_output=True,
                    text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)
        return r.returncode == 0, (r.stderr or "").strip()

    ok, err = inspect(GUARD_IMAGE)
    if ok:
        return f"guard:     {name} image {GUARD_IMAGE} found"
    if "permission denied" in err.lower():
        return (f"guard:     {name} is installed but this user may not use it (permission denied); "
                "see docs/guard-docker.md step 2")
    build = f"{name} build -t {GUARD_IMAGE} {shlex.quote(str(ROOT))}"
    for old in OLD_GUARD_IMAGES:
        if inspect(old)[0]:
            return (f"guard:     only the older image {old} found; ai-rex uses it until {GUARD_IMAGE} is built:\n"
                    f"             {build}")
    return f"guard:     {name} image {GUARD_IMAGE} not built (optional). Build it with:\n             {build}"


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
