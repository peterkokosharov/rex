# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""UI-neutral backend helpers of ``rex`` (stdlib only): the rows of ``ai-rex --show-config``, the health probe of the
backend and a URL printable without credentials. Used by ``rex doctor`` and by the front-ends (``rex cli``)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
import sys
from urllib.parse import urlsplit

from . import procgroup


def show_config(timeout: float = 10.0) -> tuple[dict[str, str], str]:
    """Rows of ``ai-rex --show-config`` (first word -> rest of the row) and an error text ('' when it ran).
    The child gets ``timeout`` seconds, then it is killed with everything it started; it also sits in a
    kill-on-close job (Windows) or its own session (POSIX), so it does not outlive the UI."""
    try:
        proc = subprocess.Popen([sys.executable, "-P", "-m", "runtime", "--show-config"], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                **procgroup.popen_kwargs())
    except OSError as exc:
        return {}, str(exc)
    group = procgroup.Group(proc)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        group.kill()
        proc.communicate()
        return {}, f"timed out after {timeout:g}s"
    finally:
        group.close()
    rows: dict[str, str] = {}
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if line.startswith("  ") and len(parts) == 2:
            rows.setdefault(parts[0], parts[1])
    return rows, ("" if proc.returncode == 0 else (err.strip() or f"exit code {proc.returncode}"))


def display_url(url: str) -> str:
    """URL for printing: scheme://host:port/path only (no user:password@, no query or fragment)."""
    try:
        u = urlsplit(url)
        host = u.hostname or ""
        port = u.port
    except ValueError:
        return url.rpartition("@")[2] if "@" in url else url
    if not u.scheme or not host:
        return url.rpartition("@")[2] if "@" in url else url
    host = f"[{host}]" if ":" in host else host
    return f"{u.scheme}://{host}{f':{port}' if port is not None else ''}{u.path}"


def probe(base_url: str, timeout: float = 3.0) -> tuple[bool, str]:
    """(reachable, detail) for ``<base_url without /v1>/health``. Any HTTP answer counts: a server is there."""
    import urllib.error
    import urllib.request
    u = urlsplit(base_url)
    if u.scheme not in ("http", "https") or not u.netloc:
        return False, f"{display_url(base_url)!r} is not an http(s) URL"
    path = u.path.rstrip("/").removesuffix("/v1")
    url = display_url(f"{u.scheme}://{u.netloc}{path}/health")  # /health needs no credentials; never print them
    local = (u.hostname or "") in ("localhost", "::1") or (u.hostname or "").startswith("127.")
    opener = urllib.request.build_opener(*([urllib.request.ProxyHandler({})] if local else []))
    try:
        with opener.open(url, timeout=timeout) as resp:
            return True, f"HTTP {resp.status} from {url}"
    except urllib.error.HTTPError as exc:
        return True, f"HTTP {exc.code} from {url}, the server answers"
    except (OSError, ValueError) as exc:
        return False, f"{url}: {getattr(exc, 'reason', exc)}"


def external_kiko(base_url: str, probe_fn: Callable[[str], tuple[bool, str]] = probe) -> bool:
    """True when BASE_URL points at a RUNNING kiko on this machine (loopback and ``/health`` answers): the one
    detection behind the kiko line of ``rex sysinfo``, the ``rex rt`` prompt and the banner label."""
    from .engine_child import is_loopback
    if not base_url or not is_loopback(base_url):
        return False
    try:
        return bool(probe_fn(base_url)[0])
    except Exception:  # noqa: BLE001 - a health probe never takes the prompt down
        return False


def product_name(base_url: str, probe_fn: Callable[[str], tuple[bool, str]] = probe) -> str:
    """``ai-rex`` with an external kiko (the engine talks to a service), else ``rex`` (direct providers, embedded)."""
    return "ai-rex" if external_kiko(base_url, probe_fn) else "rex"
