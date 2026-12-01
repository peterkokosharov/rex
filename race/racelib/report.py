# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""REPORT.md / REPORT.html from the RESULT.json files of the runs, the independent checks and the evidence scan."""

from __future__ import annotations

import json
from pathlib import Path

from .render import Doc


def load_results(runs_dir: Path) -> list[dict]:
    """Every RESULT.json directly under `runs_dir` (smoke runs live one level deeper and are not included)."""
    out = []
    for f in sorted(runs_dir.glob("*/RESULT.json")):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def token_totals(res: dict) -> tuple[int, int]:
    """(input incl. cache, output) over all models of a run."""
    by_model = (res.get("tokens") or {}).get("by_model", {})
    tin = sum(v["input"] + v["cache_read"] + v["cache_write"] for v in by_model.values())
    return tin, sum(v["output"] for v in by_model.values())


def fmt_cost(value) -> str:
    return "-" if value is None else f"${value:.2f}"


def fmt_time(seconds) -> str:
    if seconds is None:
        return "-"
    minutes, sec = divmod(int(seconds), 60)
    return f"{minutes // 60}h{minutes % 60:02d}m{sec:02d}s" if minutes >= 60 else f"{minutes}m{sec:02d}s"


def fmt_check(check: dict | None) -> str:
    if not check:
        return "not checked"
    if not check.get("ran"):
        return "n/a"
    tests = "?" if check.get("tests") is None else check["tests"]
    return f"{'PASS' if check['passed'] else 'FAIL'} ({tests} tests)"


def summary_rows(results: list[dict], checks: dict) -> list[list]:
    rows = []
    for r in results:
        tin, tout = token_totals(r)
        rows.append([r["runtime"], f"{r['pair']}: {r['architect']} / {r['executor']}", r.get("verdict", "-"),
                     fmt_time(r.get("wall_time_s")), r.get("calls", "-"), f"{tin:,} / {tout:,}",
                     fmt_cost((r.get("tokens") or {}).get("cost_usd")), r.get("total_rejects", "-"),
                     f"{r['peak_mem_mb']:.0f} MB" if "peak_mem_mb" in r else "-", fmt_check(checks.get(r["run"]))])
    return rows


def detail_section(doc: Doc, res: dict, check: dict | None, flags: list[str]) -> None:
    doc.h(3, f"{res['run']}")
    steps = res.get("steps", [])
    doc.p(f"Steps accepted {res.get('steps_accepted', 0)}/{res.get('plan_steps', 0)}; "
          f"model requests {res.get('model_requests', 0)}; HTTP errors {res.get('http_errors', 0)}.")
    if steps:
        doc.table(["step", "status", "attempts", "rejects", "reject reasons"],
                  [[s["n"], s["status"], s["attempts"], s["rejects"], " | ".join(s["reject_reasons"])]
                   for s in steps])
    harness = (res.get("harness_side") or {}).get("failures", [])
    if harness:
        doc.p("Harness failures (not the model's fault): " + "; ".join(f"call {h['call']}: {h['error']}"
                                                                      for h in harness))
    model = res.get("model_side") or {}
    if model.get("runtime_errors") or model.get("call_timeouts"):
        doc.p(f"Model/runtime side: {len(model.get('runtime_errors', []))} runtime errors, "
              f"{model.get('call_timeouts', 0)} call timeouts.")
    if check and check.get("reasons"):
        doc.p("Independent check: " + "; ".join(check["reasons"]))
    doc.ul(flags or ["nothing suspicious found in the evidence"])


def token_section(doc: Doc, results: list[dict]) -> None:
    rows = []
    for r in results:
        tokens = r.get("tokens") or {}
        for group in ("by_model", "by_role"):
            for name, t in tokens.get(group, {}).items():
                rows.append([r["run"], group[3:], name, t["requests"], t["input"], t["output"], t["cache_read"],
                             t["cache_write"], fmt_cost(t.get("cost_usd")) if group == "by_model" else ""])
    doc.table(["run", "by", "name", "requests", "input", "output", "cache read", "cache write", "would cost"], rows)


def build_report(results: list[dict], checks: dict, suspects: dict, task_name: str = "") -> Doc:
    """Pure: no files, no Docker. `checks` and `suspects` are keyed by run id."""
    doc = Doc("Race report")
    doc.p(f"Task: {task_name or 'unknown'}. {len(results)} run(s). Cost is what the tokens would cost at the list "
          "prices in prices.toml, not what was paid; a dash means no price is known for a model.")
    doc.h(2, "Summary: runtime x model pair")
    doc.table(["runtime", "pair (architect / executor)", "verdict", "wall time", "calls", "tokens in / out",
               "would cost", "rejects", "peak memory", "independent check"], summary_rows(results, checks))
    doc.p("Verdict is the architect's own final word. The independent check runs the task's test command in a fresh "
          "container from the final files; trust it over the verdict.")
    doc.h(2, "Independent check")
    rows = [[r["run"], fmt_check(checks.get(r["run"])), "; ".join((checks.get(r["run"]) or {}).get("reasons", []))]
            for r in results]
    doc.table(["run", "result", "notes"], rows)
    doc.h(2, "Suspicious (look at the evidence git of each run)")
    for r in results:
        doc.p(f"{r['run']}: " + (f"{len(suspects.get(r['run'], []))} finding(s)" if suspects.get(r["run"])
                                  else "none"))
        if suspects.get(r["run"]):
            doc.ul(suspects[r["run"]])
    doc.h(2, "Run details")
    for r in results:
        detail_section(doc, r, checks.get(r["run"]), suspects.get(r["run"], []))
    doc.h(2, "Tokens by model and role")
    token_section(doc, results)
    doc.h(2, "Sources")
    doc.p("Prices: race/prices.toml (source URL and date per model). Runs: RESULT.json of each run folder. "
          "Evidence: runs/<run>/_harness/evidence.git.")
    return doc


def write_report(out_dir: Path, doc: Doc) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    md, page = out_dir / "REPORT.md", out_dir / "REPORT.html"
    md.write_text(doc.markdown(), encoding="utf-8")
    page.write_text(doc.html(), encoding="utf-8")
    return [md, page]
