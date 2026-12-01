#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Blind race for coding-agent runtimes: one task, several runtimes x model pairs, one config file.

  python3 race.py models                 list the models kiko offers
  python3 race.py check                  prerequisites: engine, kiko, models, image, task
  python3 race.py build                  build the box image (rex = this repository's HEAD)
  python3 race.py run --smoke            tiny task, all combinations (a few minutes)
  python3 race.py run                    the real race
  python3 race.py status                 table of the runs
  python3 race.py report                 REPORT.md + REPORT.html with an independent check
  python3 race.py cleanup                remove race containers and the network (--images: the image too)

All commands read race.toml (or --config FILE). See README.md and RUNBOOK.md.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from racelib import config as cfgmod  # noqa: E402
from racelib import report, taskfile, verify  # noqa: E402
from racelib.engine import Engine, EngineError  # noqa: E402
from racelib.run import Run, Setup  # noqa: E402

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SMOKE_TASK = HERE / "tasks" / "smoke.md"


def kiko_models(url: str) -> list[str]:
    """Model ids from kiko's OpenAI-style GET /v1/models; raises OSError when kiko is not reachable."""
    with urllib.request.urlopen(url.rstrip("/") + "/v1/models", timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return sorted(str(m.get("id")) for m in data.get("data", []) if isinstance(m, dict))


def load_config(args: argparse.Namespace) -> cfgmod.Config:
    try:
        return cfgmod.load(args.config)
    except cfgmod.ConfigError as exc:
        raise SystemExit(f"config error: {exc}") from exc


def cmd_models(args: argparse.Namespace) -> int:
    cfg = load_config(args)
    try:
        print("\n".join(kiko_models(cfg.kiko_url)))
    except OSError as exc:
        raise SystemExit(f"cannot reach kiko at {cfg.kiko_url}: {exc}") from exc
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    cfg = load_config(args)
    bad = 0

    def show(ok: bool, text: str) -> None:
        nonlocal bad
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {text}")

    try:
        eng = Engine(cfg.engine)
        show(eng.run("info").returncode == 0, f"{eng.name} daemon reachable")
        show(eng.image_exists(cfg.image), f"image {cfg.image} exists (else: python3 race.py build)")
    except EngineError as exc:
        show(False, str(exc))
    try:
        models = kiko_models(cfg.kiko_url)
        show(True, f"kiko answers at {cfg.kiko_url} ({len(models)} models)")
        for pair in cfg.pairs:
            for role, name in (("architect", pair.architect), ("executor", pair.executor)):
                show(name in models, f"pair {pair.name} {role} {name!r} listed by kiko")
    except OSError as exc:
        show(False, f"kiko not reachable at {cfg.kiko_url}: {exc}")
    show(subprocess.run(["git", "--version"], capture_output=True).returncode == 0, "git on the host")
    show(cfg.task.is_file(), f"task file {cfg.task}")
    return 1 if bad else 0


def cmd_build(args: argparse.Namespace) -> int:
    cfg = load_config(args)
    eng = Engine(cfg.engine)
    ctx = HERE / "image"
    commit = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True,
                            check=True).stdout.strip()
    subprocess.run(["git", "-C", str(REPO), "archive", "--format=tar", "-o", str(ctx / "rex.tar"), commit],
                   check=True)
    (ctx / "rex-commit.txt").write_text(commit + "\n", encoding="ascii")
    print(f"rex commit {commit} (committed state only); building {cfg.image} with {eng.name}")
    return subprocess.run([eng.name, "build", "-t", cfg.image, "-f", str(ctx / "Dockerfile"), str(ctx)]).returncode


def pick(value: str, known: list[str], what: str) -> list[str]:
    names = known if value == "all" else value.split(",")
    unknown = [n for n in names if n not in known]
    if unknown:
        raise SystemExit(f"unknown {what} {unknown}; configured: {known}")
    return names


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args)
    task_file = SMOKE_TASK if args.smoke else cfg.task
    task = taskfile.load(task_file)
    eng = Engine(cfg.engine)
    net = eng.net(cfg.proxy_bind, cfg.proxy_host)
    if net.note:
        print(f"note: {net.note}")
    setup = Setup(cfg, eng, net, task, task_file.name, args.smoke)
    by_name = {p.name: p for p in cfg.pairs}
    paused = 0
    for pname in pick(args.pair, list(by_name), "pair"):
        for runtime in pick(args.runtime, cfg.runtimes, "runtime"):
            if Run(setup, by_name[pname], runtime, args.fresh).execute() == "paused":
                paused += 1
                if args.stop_on_pause:
                    return 3
    return 3 if paused else 0


def cmd_status(args: argparse.Namespace) -> int:
    cfg = load_config(args)
    base = cfg.runs_dir / ("smoke" if args.smoke else "")
    print(f"{'run':<22}{'verdict':<15}{'wall s':>8}{'steps ok':>9}{'rej':>5}{'peak MB':>9}{'cost':>9}{'harness':>8}")
    for d in sorted(p for p in base.glob("*-*") if p.is_dir()):
        res = d / "RESULT.json"
        state = d / "_harness" / "state.json"
        if res.is_file():
            r = json.loads(res.read_text(encoding="utf-8"))
            steps = f"{r.get('steps_accepted', '-')}/{r.get('plan_steps', '-')}"
            print(f"{r['run']:<22}{r['verdict']:<15}{r.get('wall_time_s', '-'):>8}{steps:>9}"
                  f"{r.get('total_rejects', '-'):>5}{r.get('peak_mem_mb', '-'):>9}"
                  f"{report.fmt_cost((r.get('tokens') or {}).get('cost_usd')):>9}"
                  f"{len(r.get('harness_side', {}).get('failures', [])):>8}")
        elif state.is_file():
            s = json.loads(state.read_text(encoding="utf-8"))
            print(f"{d.name:<22}{'IN PROGRESS':<15}{s['elapsed']:>8.0f}   paused: {s.get('paused')}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    cfg = load_config(args)
    runs = cfg.runs_dir / ("smoke" if args.smoke else "")
    results = report.load_results(runs)
    if not results:
        raise SystemExit(f"no finished runs (RESULT.json) under {runs}")
    task = taskfile.load(SMOKE_TASK if args.smoke else cfg.task)
    vdir = cfg.base_dir / "verify" / ("smoke" if args.smoke else "")
    checks, suspects = {}, {}
    eng = None if args.no_verify else Engine(cfg.engine)
    for res in results:
        rid = res["run"]
        checks[rid] = verify.load_verify(vdir / rid)
        if eng and (args.recheck or checks[rid] is None):
            print(f"[{rid}] independent check ...", flush=True)
            checks[rid] = verify.verify_run(eng, cfg.image, runs / rid / "app", task, f"race-verify-{rid}")
            verify.save_verify(vdir / rid, checks[rid])
        suspects[rid] = verify.suspicious(runs / rid)
    doc = report.build_report(results, checks, suspects, (SMOKE_TASK if args.smoke else cfg.task).name)
    for path in report.write_report(cfg.base_dir / "results" / ("smoke" if args.smoke else ""), doc):
        print(f"wrote {path}")
    return 0


def cmd_cleanup(args: argparse.Namespace) -> int:
    cfg = load_config(args)
    eng = Engine(cfg.engine)
    names = eng.run("ps", "-a", "--filter", "name=^race-", "--format", "{{.Names}}").stdout.split()
    for name in names:
        eng.run("rm", "-f", name)
        print(f"removed container {name}")
    if eng.name == "docker":
        eng.run("network", "rm", "race-net")
    if args.images:
        eng.run("rmi", cfg.image)
        print(f"removed image {cfg.image}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=HERE / "race.toml", help="config file (default: race.toml)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("models", "check", "build", "cleanup"):
        sub.add_parser(name)
    sub.choices["cleanup"].add_argument("--images", action="store_true", help="also remove the box image")
    for name in ("run", "status", "report"):
        p = sub.add_parser(name)
        p.add_argument("--smoke", action="store_true", help="the tiny smoke task; results under runs/smoke")
    r = sub.choices["run"]
    r.add_argument("--pair", default="all", help="pair name, a comma list or all")
    r.add_argument("--runtime", default="all", help="rex, claude, goose, a comma list or all")
    r.add_argument("--fresh", action="store_true", help="delete the run folder and start the run again")
    r.add_argument("--stop-on-pause", action="store_true", help="stop the whole race at the first paused run")
    rep = sub.choices["report"]
    rep.add_argument("--no-verify", action="store_true", help="skip the container check (use saved results only)")
    rep.add_argument("--recheck", action="store_true", help="run the independent check again")
    return ap


COMMANDS = {"models": cmd_models, "check": cmd_check, "build": cmd_build, "run": cmd_run, "status": cmd_status,
            "report": cmd_report, "cleanup": cmd_cleanup}


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    try:
        return COMMANDS[args.cmd](args)
    except EngineError as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
