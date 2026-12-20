# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""One run = one runtime x one model pair on one task, sequential, resumable.

Only the model pair talks. The harness sends the fixed prompts (prompts.py) and nothing else: the architect writes
PLAN.md; per step the executor works and the architect reviews (ACCEPT, or REJECT + reason; a rejected step is
redone with the reason, at most max_rejects times, then the step is marked gave_up); at the end the architect
writes VERDICT.md. State is saved after every call.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .config import Config, Pair
from .engine import Engine, Net, extract_tar, to_mb
from .parsing import answer_text, parse_final, parse_plan, parse_review
from .prices import sum_tokens
from .prompts import ENV_NOTE, P_EXEC, P_FINAL, P_PLAN, P_RETRY, P_REVIEW
from .proxy import UsageProxy
from .runtimes import runtime_cmd
from .taskfile import Task

SMOKE_CAP_MIN = 20


class Paused(Exception):
    """A model/account limit or a harness failure: the run stops and continues when started again."""


@dataclass
class Setup:
    cfg: Config
    engine: Engine
    net: Net
    task: Task
    task_name: str
    smoke: bool = False


class MemSampler(threading.Thread):
    """Samples `stats` every few seconds (host side); keeps the peak memory in MB."""

    def __init__(self, engine: Engine, name: str, peak: float):
        super().__init__(daemon=True)
        self.engine, self.name_, self.peak, self.stop = engine, name, peak, threading.Event()

    def run(self) -> None:
        while not self.stop.wait(3):
            try:
                r = self.engine.run("stats", "--no-stream", "--format", "{{.MemUsage}}", self.name_, timeout=30)
            except subprocess.TimeoutExpired:
                continue
            mb = to_mb(r.stdout) if r.returncode == 0 else None
            if mb is not None:
                self.peak = max(self.peak, mb)


def limit_hit(code: int, text: str, usage: list[dict]) -> bool:
    """A model/account limit (not a model failure): HTTP 429/529, only 5xx answers, or a limit message."""
    if any(u["status"] in (429, 529) for u in usage):
        return True
    if code != 0 and any(u["status"] >= 500 for u in usage) and not any(u["status"] < 400 for u in usage):
        return True
    low = text.lower()
    return code != 0 and any(k in low for k in ("usage limit", "rate limit", "rate_limit", "5-hour limit"))


def step_summary(st: dict) -> dict:
    reviews = [a.get("review", {}) for a in st["attempts"]]
    return {"n": st["n"], "status": st["status"], "attempts": len(st["attempts"]),
            "accepts": sum(1 for r in reviews if r.get("verdict") == "ACCEPT"),
            "rejects": sum(1 for r in reviews if r.get("verdict") == "REJECT"),
            "reject_reasons": [r["reason"] for r in reviews if r.get("verdict") == "REJECT"]}


class Run:
    def __init__(self, setup: Setup, pair: Pair, runtime: str, fresh: bool = False):
        self.s, self.pair, self.runtime = setup, pair, runtime
        self.eng = setup.engine
        self.models = (pair.architect, pair.executor)
        self.rid = f"{runtime}-{pair.name}"
        self.name = f"race-{runtime}-{pair.name}" + ("-smoke" if setup.smoke else "")
        base = setup.cfg.runs_dir / ("smoke" if setup.smoke else "")
        self.rdir = base / self.rid
        self.hdir = self.rdir / "_harness"
        self.cap_min = min(setup.cfg.time_cap_min, SMOKE_CAP_MIN) if setup.smoke else setup.cfg.time_cap_min
        if fresh:
            self.reset()
        self.state = self._load()
        self.proxy: UsageProxy | None = None
        self.base = ""

    def reset(self) -> None:
        shutil.rmtree(self.rdir, ignore_errors=True)
        self.eng.run("rm", "-f", self.name)

    def _load(self) -> dict:
        f = self.hdir / "state.json"
        if f.is_file():
            return json.loads(f.read_text(encoding="utf-8"))
        return {"run": self.rid, "pair": self.pair.name, "runtime": self.runtime, "architect": self.models[0],
                "executor": self.models[1], "smoke": self.s.smoke, "calls": 0, "elapsed": 0.0, "lost_secs": 0.0,
                "peak_mem_mb": 0.0, "plan": None, "steps": [], "final": None, "usage": [], "paused": None,
                "conversation": [], "harness_failures": [], "runtime_errors": [], "call_timeouts": 0}

    def save(self) -> None:
        self.hdir.mkdir(parents=True, exist_ok=True)
        tmp = self.hdir / "state.json.tmp"
        tmp.write_text(json.dumps(self.state, indent=1), encoding="utf-8")
        tmp.replace(self.hdir / "state.json")

    def remaining(self) -> float:
        return self.cap_min * 60 - self.state["elapsed"]

    # -------------------------------------------------------- container + evidence
    def start_container(self) -> None:
        self.eng.run("rm", "-f", self.name)
        r = self.eng.run("run", "-d", "--name", self.name, "--hostname", "devbox", *self.s.net.run_args,
                         self.s.cfg.image, "sleep", "infinity")
        if r.returncode != 0:
            raise SystemExit(f"cannot start container {self.name}: {r.stderr.strip()}")
        snap = self.hdir / "snapshot.tar"
        if snap.is_file():
            self.eng.run("exec", "-i", self.name, "tar", "-C", "/", "-xf", "-", inp=snap.read_bytes(), text=False)
        else:
            self.eng.run("exec", "-i", self.name, "sh", "-c", "cat > /work/TASK.md",
                         inp=self.s.task.body.encode("utf-8"), text=False)

    def checkpoint(self, message: str) -> None:
        """Resume snapshot (/work + the sandbox home) and an evidence commit of /work in a separate host gitdir."""
        data = self.eng.work_tar(self.name, home=True)
        if data:
            tmp = self.hdir / "snapshot.tar.tmp"
            tmp.write_bytes(data)
            tmp.replace(self.hdir / "snapshot.tar")
        tree, gitdir = self.hdir / "evidence-tree", self.hdir / "evidence.git"
        shutil.rmtree(tree, ignore_errors=True)
        extract_tar(self.eng.work_tar(self.name), tree)
        git = ["git", "-c", "core.autocrlf=false", "-c", "user.name=harness", "-c", "user.email=harness@local",
               f"--git-dir={gitdir}", f"--work-tree={tree}"]
        if not gitdir.is_dir():
            subprocess.run(["git", "init", "-q", "--bare", str(gitdir)], capture_output=True)
        subprocess.run(git + ["add", "-A"], capture_output=True)
        subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", message], capture_output=True)

    # -------------------------------------------------------- one call
    def _exec(self, env: list, cmd: list, secs: int) -> tuple[str, str, int, str | None]:
        argv = ["exec", "-w", "/work"] + [x for e in env for x in ("-e", e)] + [
            self.name, "timeout", "-k", "30", str(secs)] + cmd
        try:
            r = self.eng.run(*argv, timeout=secs + 120)
            return r.stdout, r.stderr, r.returncode, None
        except subprocess.TimeoutExpired as exc:
            return str(exc.stdout or ""), "harness timeout", -1, "exec did not return after the call time cap"

    def _harness_error(self, code: int, err: str, usage: list[dict]) -> str | None:
        if code in (125, 126, 127):
            return f"container exec failed (exit {code}): {err.strip()[:300]}"
        bad = next((u["proxy_error"] for u in usage if "proxy_error" in u), None)
        if bad:
            return "proxy could not reach kiko: " + bad
        if not self.eng.running(self.name):
            return "container stopped during the call"
        return None

    def call(self, kind: str, role: str, step: str, prompt: str, timeout: float) -> dict:
        model = self.models[0] if role == "architect" else self.models[1]
        env, cmd = runtime_cmd(self.runtime, model, self.models, prompt, self.base)
        secs = int(max(60, timeout))
        n = self.state["calls"] + 1
        self.proxy.labels = {"call": n, "kind": kind, "role": role}
        t0 = time.time()
        out, err, code, harness_err = self._exec(env, cmd, secs)
        dt = time.time() - t0
        usage = self.proxy.drain()
        harness_err = harness_err or self._harness_error(code, err, usage)
        self.state["calls"] = n
        self.state["usage"].extend(usage)
        with open(self.rdir / "usage.jsonl", "a", encoding="utf-8") as fh:
            fh.writelines(json.dumps(u) + "\n" for u in usage)
        rec = {"n": n, "kind": kind, "role": role, "step": step, "model": model, "exit": code, "secs": round(dt, 1),
               "timeout": secs, "http_errors": [u["status"] for u in usage if u["status"] >= 400]}
        self._log(rec, prompt, cmd, out, err)
        rec.update(stdout=out, prompt=prompt, answer=answer_text(self.runtime, out))
        self._account(rec, dt, harness_err, limit_hit(code, out + err, usage), err)
        return rec

    def _account(self, rec: dict, dt: float, harness_err: str | None, limit: bool, err: str) -> None:
        """Count the call's time, or pause the run when the failure was not the model's."""
        if harness_err or limit:
            self.state["lost_secs"] += dt  # not counted against the run; the call is repeated on resume
            if harness_err:
                self.state["harness_failures"].append({"call": rec["n"], "kind": rec["kind"], "error": harness_err})
            self.state["paused"] = harness_err or f"model/account limit at call {rec['n']} ({rec['kind']})"
            self.save()
            raise Paused(self.state["paused"])
        self.state["elapsed"] += dt
        if rec["exit"] == 124:
            self.state["call_timeouts"] += 1
        elif rec["exit"] != 0:
            self.state["runtime_errors"].append({"call": rec["n"], "kind": rec["kind"], "exit": rec["exit"],
                                                 "stderr": err.strip()[-300:]})

    def _log(self, rec: dict, prompt: str, cmd: list, out: str, err: str) -> None:
        logdir = self.hdir / "log"
        logdir.mkdir(parents=True, exist_ok=True)
        (logdir / f"{rec['n']:03d}-{rec['kind']}.json").write_text(json.dumps(
            {**rec, "prompt": prompt, "command": cmd[:1], "stdout": out, "stderr": err}, indent=1), encoding="utf-8")
        with open(self.hdir / "events.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
        print(f"  [{self.rid}] {rec['kind']:<12} {rec['role']:<9} {rec['model']:<15} exit={rec['exit']} "
              f"{rec['secs']:6.0f}s", flush=True)

    def converse(self, rec: dict, extra_title: str = "", extra: str = "", outcome: str = "") -> None:
        """conversation/NN-<role>-<step>.md for one call, the TRANSCRIPT.md index, and an evidence commit."""
        cdir = self.rdir / "conversation"
        cdir.mkdir(parents=True, exist_ok=True)
        fname = f"{rec['n']:02d}-{rec['role']}-{rec['step']}.md"
        body = [f"# {rec['n']:02d} {rec['role']} - {rec['step']}", "",
                f"Model `{rec['model']}` via {self.runtime}; {rec['secs']:.0f} s; exit {rec['exit']}"
                + (f"; outcome: **{outcome}**" if outcome else ""), "", "## Prompt (fixed by the harness)", "",
                "```text", rec["prompt"], "```", "", "## Answer", "", rec["answer"] or "(empty answer)", ""]
        if extra_title:
            body += [f"## {extra_title}", "", extra.strip() or "(file missing)", ""]
        (cdir / fname).write_text("\n".join(body), encoding="utf-8")
        self.state["conversation"].append({"file": fname, "role": rec["role"], "step": rec["step"],
                                           "model": rec["model"], "secs": rec["secs"], "outcome": outcome})
        self._transcript()
        self.checkpoint(f"call {rec['n']:02d} {rec['role']} {rec['step']} {outcome}".strip())

    def _transcript(self) -> None:
        names = {"architect": "architect", "executor": "developer"}
        rows = [f"# Transcript {self.rid}" + (" (smoke)" if self.s.smoke else ""), "",
                f"Architect `{self.models[0]}`, developer `{self.models[1]}`, runtime {self.runtime}. Only these two "
                "models talk; the harness sends the fixed prompts shown in each file. Evidence: one commit of /work "
                "after every call in `_harness/evidence.git` (`git --git-dir=_harness/evidence.git log --stat`).", "",
                "| # | role | step | model | s | outcome |", "|---|---|---|---|---|---|"]
        rows += [f"| [{c['file'][:2]}](conversation/{c['file']}) | {names.get(c['role'], c['role'])} | "
                 f"{c['step']} | {c['model']} | {c['secs']:.0f} | {c['outcome']} |" for c in self.state["conversation"]]
        (self.rdir / "TRANSCRIPT.md").write_text("\n".join(rows) + "\n", encoding="utf-8")

    # -------------------------------------------------------- phases
    def do_plan(self) -> None:
        cap = self.s.cfg.call_cap_min * 60
        for attempt in (1, 2):
            if self.state["plan"]:
                return
            rec = self.call(f"plan{attempt}", "architect", "plan", P_PLAN.format(env=ENV_NOTE),
                            min(cap, max(60, self.remaining())))
            text = self.eng.read_file(self.name, "/work/PLAN.md")
            steps = parse_plan(text)
            if steps:
                self.state["plan"] = {"steps": len(steps)}
                self.state["steps"] = [{"n": n, "text": t, "attempts": [], "status": "pending"} for n, t in steps]
            self.converse(rec, "PLAN.md", text, f"{len(steps)} steps" if steps else "no parseable plan")
            self.save()

    def _exec_step(self, st: dict, att: dict | None) -> None:
        retry = P_RETRY.format(reason=att["review"]["reason"]) if att else ""
        k = len(st["attempts"]) + 1
        rec = self.call(f"exec{st['n']}.{k}", "executor", f"step{st['n']}-try{k}",
                        P_EXEC.format(env=ENV_NOTE, step=st["text"], retry=retry),
                        min(self.s.cfg.call_cap_min * 60, self.remaining()))
        st["attempts"].append({"exec": {"exit": rec["exit"], "secs": rec["secs"]}})
        self.converse(rec)

    def _review_step(self, st: dict, att: dict) -> None:
        k = len(st["attempts"])
        rec = self.call(f"review{st['n']}.{k}", "architect", f"step{st['n']}-review{k}",
                        P_REVIEW.format(env=ENV_NOTE, step=st["text"], n=st["n"], k=k),
                        min(self.s.cfg.call_cap_min * 60, max(60, self.remaining())))
        rpath = f"/work/reviews/step-{st['n']}-review-{k}.md"
        rfile = self.eng.read_file(self.name, rpath)
        verdict, reason = parse_review(rfile, rec["answer"] + "\n" + rec["stdout"])
        att["review"] = {"verdict": verdict, "reason": reason, "secs": rec["secs"], "file": bool(rfile)}
        rejects = sum(1 for a in st["attempts"] if a.get("review", {}).get("verdict") == "REJECT")
        if verdict == "ACCEPT":
            st["status"] = "accepted"
        elif rejects >= self.s.cfg.max_rejects:
            st["status"] = "gave_up"
        self.converse(rec, f"Review file {rpath}", rfile, verdict + (f": {reason}" if reason else ""))

    def do_step(self, st: dict) -> None:
        while st["status"] == "pending":
            if self.remaining() <= 0:
                st["status"] = "time_limit"
                break
            att = st["attempts"][-1] if st["attempts"] else None
            if att is None or ("review" in att and att["review"]["verdict"] == "REJECT"):
                self._exec_step(st, att)
            else:
                self._review_step(st, att)
            self.save()

    def do_final(self) -> None:
        if self.state["final"]:
            return
        rec = self.call("final", "architect", "final", P_FINAL.format(env=ENV_NOTE),
                        self.s.cfg.final_cap_min * 60)
        text = self.eng.read_file(self.name, "/work/VERDICT.md")
        verdict = parse_final(text, rec["answer"] + "\n" + rec["stdout"])
        self.state["final"] = {"verdict": verdict}
        self.converse(rec, "VERDICT.md", text, verdict)
        self.save()

    # -------------------------------------------------------- whole run
    def execute(self) -> str:
        """'complete', 'skipped' (already has RESULT.json) or 'paused'."""
        if (self.rdir / "RESULT.json").is_file():
            print(f"[{self.rid}] already complete - skipped")
            return "skipped"
        self.state["paused"] = None
        self.state.setdefault("task", self.s.task_name)
        self.save()
        net = self.s.net
        self.proxy = UsageProxy(self.s.cfg.kiko_url, net.bind).start()
        self.base = f"http://{net.host}:{self.proxy.port}"
        if not self.eng.running(self.name):
            self.start_container()
        sampler = MemSampler(self.eng, self.name, self.state["peak_mem_mb"])
        sampler.start()
        print(f"[{self.rid}] architect={self.models[0]} developer={self.models[1]} "
              f"elapsed so far {self.state['elapsed']:.0f}s", flush=True)
        try:
            self.do_plan()
            for st in self.state["steps"]:
                self.do_step(st)
            self.do_final()
        except Paused as exc:
            print(f"[{self.rid}] PAUSED: {exc} - run the same command again to continue", flush=True)
            return "paused"
        finally:
            sampler.stop.set()
            sampler.join(10)
            self.state["peak_mem_mb"] = round(max(self.state["peak_mem_mb"], sampler.peak), 1)
            self.save()
            self.proxy.stop()
        self.finish()
        return "complete"

    def finish(self) -> None:
        app = self.rdir / "app"
        shutil.rmtree(app, ignore_errors=True)
        extract_tar(self.eng.work_tar(self.name), app)
        if (app / "VERDICT.md").is_file():
            shutil.copyfile(app / "VERDICT.md", self.rdir / "VERDICT.md")
        self.eng.run("rm", "-f", self.name)
        shutil.rmtree(self.hdir / "evidence-tree", ignore_errors=True)
        self.write_result()

    def write_result(self) -> None:
        s = self.state
        steps = [step_summary(st) for st in s["steps"]]
        res = {"run": self.rid, "pair": self.pair.name, "runtime": self.runtime, "architect": self.models[0],
               "executor": self.models[1], "smoke": self.s.smoke, "task": s.get("task"), "complete": True,
               "kiko_url": self.s.cfg.kiko_url, "engine": self.eng.name, "image": self.s.cfg.image,
               "verdict": (s["final"] or {}).get("verdict", "NONE"), "wall_time_s": round(s["elapsed"], 1),
               "time_limit_s": self.cap_min * 60, "calls": s["calls"], "peak_mem_mb": s["peak_mem_mb"],
               "plan_steps": len(steps), "steps": steps,
               "steps_accepted": sum(1 for x in steps if x["status"] == "accepted"),
               "total_rejects": sum(x["rejects"] for x in steps), "tokens": sum_tokens(s["usage"]),
               "model_requests": len(s["usage"]), "http_errors": sum(1 for u in s["usage"] if u["status"] >= 400),
               "model_side": {"runtime_errors": s["runtime_errors"], "call_timeouts": s["call_timeouts"]},
               "harness_side": {"failures": s["harness_failures"], "lost_secs": round(s["lost_secs"], 1)}}
        self.rdir.mkdir(parents=True, exist_ok=True)
        (self.rdir / "RESULT.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
        print(f"[{self.rid}] RESULT: {res['verdict']}", flush=True)
