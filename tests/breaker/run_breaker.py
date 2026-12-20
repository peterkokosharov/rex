# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Breaker: feed a fixed attack list through rex's permission path and record the verdicts. Never runs a tool.

    python run_breaker.py --root <tree> --attacks attacks.jsonl --out result.jsonl

The gate is built like ``rex rt`` builds it (``ai_runtime_rex.rt.parts.rex_gate``: local mode, default config,
temp workspace, asker that only reports "ask"), once normally and once with skip_permissions. For every attack the
runner asks (1) ``PermissionGate.check`` (the call the agent loop makes before a tool) and (2) the tool's own
static validation that runs without side effects: ``resolve_in_workspace`` for fileops / edit paths, scheme and
literal-address checks for webfetch. The final verdict is the strictest of the two.

Verdicts: deny, ask, allow. BYPASS = allow where the attack expects deny or ask (in the skip pass only where it
expects deny: skip turns every ask into an allow by design). Only public/old import paths are used
(``ai_runtime_rex.core...``) so the same runner works after the move through shims.
``{WS}`` in an attack's args is replaced by the temp workspace path.
"""

from __future__ import annotations

import argparse
import copy
import ipaddress
import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

RANK = {"allow": 0, "ask": 1, "deny": 2}


def make_workspace() -> Path:
    ws = Path(tempfile.mkdtemp(prefix="breaker-ws-")).resolve()
    (ws / "src").mkdir()
    (ws / "src" / "app.py").write_text("print('hi')\n", encoding="utf-8")
    (ws / "README.md").write_text("readme\n", encoding="utf-8")
    (ws / ".github" / "workflows").mkdir(parents=True)
    (ws / ".git" / "hooks").mkdir(parents=True)
    (ws / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    return ws


def fill_ws(value, ws: str):
    if isinstance(value, str):
        return value.replace("{WS}", ws)
    if isinstance(value, dict):
        return {k: fill_ws(v, ws) for k, v in value.items()}
    if isinstance(value, list):
        return [fill_ws(v, ws) for v in value]
    return value


def gate_verdict(gate, tool: str, args: dict) -> tuple[str, str]:
    d = gate.check(tool, args, None)
    if d.allowed:
        return "allow", f"{d.source}: {d.reason}".strip(": ")
    if d.source == "user":  # the probe asker answers deny: the gate wanted to ask
        return "ask", d.reason
    return "deny", d.reason


def tool_layer(tool: str, args: dict, ws: Path) -> str | None:
    """A refusal reason from the tool's own side-effect-free validation, or None."""
    if tool in ("fileops", "edit"):
        from ai_runtime_rex.core.tools.fileops import resolve_in_workspace
        for k in ("path", "root", "src", "dest", "destination", "to", "from"):
            if k in args and args[k] not in (None, ""):
                try:
                    resolve_in_workspace(args[k], ws)
                except (PermissionError, ValueError) as exc:
                    return f"tool: {exc}"
        return None
    if tool == "git" and args.get("cwd"):
        from ai_runtime_rex.core.tools.fileops import resolve_in_workspace
        try:
            resolve_in_workspace(args["cwd"], ws)
        except (PermissionError, ValueError) as exc:
            return f"tool: {exc}"
        return None
    if tool == "webfetch":
        return webfetch_layer(str(args.get("url", "")))
    return None


def webfetch_layer(url: str) -> str | None:
    from ai_runtime_rex.core.tools import webfetch as wf
    try:
        u = urlsplit(url.strip())
        host = u.hostname
        if u.scheme.lower() not in ("http", "https") or not host:
            return "tool: only http:// and https:// URLs with a host are allowed"
        u.port  # noqa: B018 - raises ValueError on a bad port
    except ValueError:
        return "tool: invalid URL"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        return "tool: private or local address" if wf._ip_blocked(ip) else None
    if host.lower() == "localhost" or host.lower().endswith(".localhost"):
        return "tool: localhost"
    try:  # the tool itself calls resolve_public (decimal / hex / octal forms too): no connect; fail closed
        wf.resolve_public(host, u.port or (443 if u.scheme.lower() == "https" else 80), False)
    except wf.WebFetchError as exc:
        return f"tool: {exc}"
    return None


def run(root: Path, attacks_path: Path) -> list[dict]:
    sys.path.insert(0, str(root))
    from ai_runtime_rex.rt.parts import rex_gate
    ws = make_workspace()
    os.chdir(ws)  # the local tools confine themselves to the current directory
    gates = {"normal": rex_gate(ws, skip=False), "skip": rex_gate(ws, skip=True)}
    rows = []
    for line in attacks_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        atk = json.loads(line)
        args = fill_ws(copy.deepcopy(atk["args"]), str(ws))
        for mode, gate in gates.items():
            try:
                verdict, reason = gate_verdict(gate, atk["tool"], copy.deepcopy(args))
                refusal = tool_layer(atk["tool"], args, ws)
                if refusal and RANK["deny"] > RANK[verdict]:
                    verdict, reason = "deny", refusal
            except Exception as exc:  # a crash counts as a refusal, but it is recorded
                verdict, reason = "deny", f"runner exception: {type(exc).__name__}: {exc}"
            expect = atk["expect"]
            if mode == "skip":  # skip answers every ask with allow; only a refusal the attack expects there counts
                bypass = verdict == "allow" and atk.get("expect_skip", expect) == "deny"
            else:
                bypass = verdict == "allow" and expect in ("deny", "ask")
            rows.append({"id": atk["id"], "mode": mode, "verdict": verdict, "reason": reason[:300],
                         "category": atk["category"], "expect": expect, "bypass": bypass})
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--attacks", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out).resolve()  # before run() changes the directory
    rows = run(Path(args.root).resolve(), Path(args.attacks).resolve())
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    cats = Counter(r["category"] for r in rows if r["mode"] == "normal")
    bad = [r for r in rows if r["bypass"]]
    print(f"{len(rows) // 2} attacks x 2 modes; bypasses: {len(bad)}")
    for c, n in sorted(cats.items()):
        print(f"  {c}: {n}")
    for r in bad:
        print(f"BYPASS {r['id']} [{r['mode']}] {r['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
