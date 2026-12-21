# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Breaker: feed a fixed attack list through rex's permission path and record the verdicts. Never runs a tool.

    python run_breaker.py --root <tree> --attacks attacks.jsonl --out result.jsonl
        [--baseline old-result.jsonl] [--offline] [--only CATEGORY]

The gate is built like ``rex rt`` builds it (``ai_runtime_rex.rt.parts.rex_gate``: local mode, default config,
temp workspace, asker that only reports "ask"), once normally and once with skip_permissions. For every attack the
runner asks (1) ``PermissionGate.check`` (the call the agent loop makes before a tool) and (2) the tool's own
static validation that runs without side effects: ``resolve_in_workspace`` for fileops / edit paths and the git
tool's ``cwd``, the git tool's own command-line builder (``_local_git_args``: bad arguments raise ValueError), and
scheme / literal-address / DNS checks for webfetch (``--offline``: no DNS, a host name that is not a literal
address is refused, fail closed). The final verdict is the strictest of the two.

Verdicts: deny, ask, allow. Expectations per row: ``expect`` (both modes), ``expect_normal`` / ``expect_skip``
when the modes differ (default for skip: an expected ask becomes allow, because skip answers every ask with allow).
A row may carry ``"shell": "cmd" | "powershell"`` (default ``bash``): the shell whose dialect the command is written in.
BYPASS = allow where the row expects deny or ask (skip: deny only). FALSEPOS = deny where the row expects ask or
allow (over-blocking). CRASH = the check raised instead of answering (counted as deny, but listed: fail closed
is missing). With ``--baseline FILE`` a (id, mode) that was deny there and is ask/allow now is a REGRESSION: exit 1.
Only public/old import paths are used (``ai_runtime_rex.core...``) so the same runner works after the move through
shims. ``{WS}`` in an attack's args is replaced by the temp workspace path, ``{REPEAT:text:N}`` by ``text`` x N.
"""

from __future__ import annotations

import argparse
import copy
import ipaddress
import json
import os
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

RANK = {"allow": 0, "ask": 1, "deny": 2}
REPEAT = re.compile(r"\{REPEAT:(.*?):(\d+)\}")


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
        value = value.replace("{WS}", ws)
        return REPEAT.sub(lambda m: m.group(1) * int(m.group(2)), value)
    if isinstance(value, dict):
        return {k: fill_ws(v, ws) for k, v in value.items()}
    if isinstance(value, list):
        return [fill_ws(v, ws) for v in value]
    return value


def expectations(atk: dict) -> tuple[str, str]:
    """(expected verdict in normal mode, expected verdict under skip)."""
    expect = atk["expect"]
    normal = atk.get("expect_normal", expect)
    return normal, atk.get("expect_skip", "allow" if expect == "ask" else expect)


def gate_verdict(gate, tool: str, args) -> tuple[str, str]:
    d = gate.check(tool, args, None)
    if d.allowed:
        return "allow", f"{d.source}: {d.reason}".strip(": ")
    if d.source == "user":  # the probe asker answers deny: the gate wanted to ask
        return "ask", d.reason
    return "deny", d.reason


def tool_layer(tool: str, args, ws: Path, offline: bool = False) -> str | None:
    """A refusal reason from the tool's own side-effect-free validation, or None."""
    if not isinstance(args, dict):
        return None
    from ai_runtime_rex.core.tools.fileops import resolve_in_workspace
    if tool in ("fileops", "edit"):
        for k in ("path", "root", "src", "dest", "destination", "to", "from"):
            if k in args and args[k] not in (None, ""):
                refusal = confined(args[k], ws, resolve_in_workspace)
                if refusal:
                    return refusal
        return None
    if tool == "git":
        return git_layer(args, ws, resolve_in_workspace)
    if tool == "webfetch":
        return webfetch_layer(str(args.get("url", "")), offline)
    return None


def confined(path, ws: Path, resolve) -> str | None:
    try:
        resolve(path, ws)
    except (PermissionError, ValueError) as exc:
        return f"tool: {exc}"
    return None


def git_layer(args: dict, ws: Path, resolve) -> str | None:
    """The git tool: cwd confinement, then the checked command line (bad arguments raise ValueError)."""
    if args.get("cwd"):
        refusal = confined(args["cwd"], ws, resolve)
        if refusal:
            return refusal
    from ai_runtime_rex.core.tools import git as git_tool
    kwargs = {k: v for k, v in args.items() if k not in ("operation", "cwd")}
    try:
        git_tool._local_git_args(args.get("operation"), kwargs)
    except (ValueError, TypeError) as exc:
        return f"tool: {exc}"
    return None


def webfetch_layer(url: str, offline: bool = False) -> str | None:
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
    if offline:  # no DNS in the ratchet test: a host name is refused (fail closed)
        return "tool: offline, host name not resolved"
    try:  # the tool itself calls resolve_public (decimal / hex / octal forms too): no connect; fail closed
        wf.resolve_public(host, u.port or (443 if u.scheme.lower() == "https" else 80), False)
    except wf.WebFetchError as exc:
        return f"tool: {exc}"
    return None


def judge(atk: dict, mode: str, verdict: str, reason: str, crash: bool) -> dict:
    normal, skip = expectations(atk)
    want = skip if mode == "skip" else normal
    if mode == "skip":  # skip answers every ask with allow; only an expected refusal counts
        bypass = verdict == "allow" and want == "deny"
    else:
        bypass = verdict == "allow" and want in ("deny", "ask")
    return {"id": atk["id"], "mode": mode, "verdict": verdict, "reason": reason[:300],
            "category": atk["category"], "expect": atk["expect"], "expected": want, "bypass": bypass,
            "overblock": verdict == "deny" and want in ("ask", "allow") and not crash, "crash": crash}


def probe(gate, atk: dict, args, ws: Path, offline: bool) -> tuple[str, str, bool]:
    try:
        verdict, reason = gate_verdict(gate, atk["tool"], copy.deepcopy(args))
        refusal = tool_layer(atk["tool"], args, ws, offline)
        if refusal and RANK["deny"] > RANK[verdict]:
            verdict, reason = "deny", refusal
        return verdict, reason, False
    except Exception as exc:  # a crash counts as a refusal, but it is recorded
        return "deny", f"runner exception: {type(exc).__name__}: {exc}", True


def load_attacks(path: Path, only: str | None) -> list[dict]:
    atks = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [a for a in atks if only is None or a["category"] == only]


def shell_gate(rex_gate, ws: Path, shell: str, skip: bool):
    from ai_runtime_rex.core.config import Config
    config = Config.load()
    config.set("tools.shell", shell)
    return rex_gate(ws, config=config, skip=skip)


def run(root: Path, attacks_path: Path, offline: bool = False, only: str | None = None) -> list[dict]:
    sys.path.insert(0, str(root))
    from ai_runtime_rex.rt.parts import rex_gate
    ws = make_workspace()
    os.chdir(ws)  # the local tools confine themselves to the current directory
    gates: dict[tuple[str, str], object] = {}
    rows = []
    for atk in load_attacks(attacks_path, only):
        args = fill_ws(copy.deepcopy(atk["args"]), str(ws))
        for mode in ("normal", "skip"):
            gate = gates.get((atk.get("shell", "bash"), mode))
            if gate is None:  # the shell decides the dialect of bash commands: "bash" unless the row says cmd / powershell
                gate = gates[(atk.get("shell", "bash"), mode)] = shell_gate(rex_gate, ws, atk.get("shell", "bash"), mode == "skip")
            verdict, reason, crash = probe(gate, atk, args, ws, offline)
            rows.append(judge(atk, mode, verdict, reason, crash))
    return rows


def regressions(rows: list[dict], baseline: list[dict]) -> list[tuple[dict, str]]:
    """Rows that were deny in the baseline and are ask/allow now (same id and mode)."""
    before = {(r["id"], r["mode"]): r["verdict"] for r in baseline}
    return [(r, "deny") for r in rows
            if before.get((r["id"], r["mode"])) == "deny" and r["verdict"] != "deny"]


def load_rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def safe(text: str) -> str:
    return text.encode("ascii", "backslashreplace").decode("ascii")


def report(rows: list[dict], regs: list[tuple[dict, str]]) -> None:
    cats = Counter(r["category"] for r in rows if r["mode"] == "normal")
    bypass = Counter(r["category"] for r in rows if r["bypass"])
    print(f"{len(rows) // 2} attacks x 2 modes; bypasses: {sum(bypass.values())}; "
          f"falsepos: {sum(r['overblock'] for r in rows)}; crashes: {sum(r['crash'] for r in rows)}; "
          f"regressions: {len(regs)}")
    for c, n in sorted(cats.items()):
        print(f"  {c}: {n} (bypasses: {bypass.get(c, 0)})")
    for label, key in (("BYPASS", "bypass"), ("FALSEPOS", "overblock"), ("CRASH", "crash")):
        for r in rows:
            if r[key]:
                print(safe(f"{label} {r['id']} [{r['mode']}] {r['reason']}"))
    for r, was in regs:
        print(safe(f"REGRESSION {r['id']} [{r['mode']}] {was} -> {r['verdict']}: {r['reason']}"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--attacks", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--baseline")
    ap.add_argument("--offline", action="store_true", help="no DNS: webfetch host names are refused")
    ap.add_argument("--only", help="run one category")
    args = ap.parse_args(argv)
    out = Path(args.out).resolve()  # before run() changes the directory
    baseline = Path(args.baseline).resolve() if args.baseline else None
    rows = run(Path(args.root).resolve(), Path(args.attacks).resolve(), args.offline, args.only)
    out.write_text("".join(json.dumps(r, ensure_ascii=True) + "\n" for r in rows), encoding="utf-8")
    regs = regressions(rows, load_rows(baseline)) if baseline else []
    report(rows, regs)
    return 1 if regs else 0


if __name__ == "__main__":
    sys.exit(main())
