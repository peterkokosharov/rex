#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Run the `rex rt` test scenarios of docs/testing/LINUX-RT-RUNBOOK.md and keep the evidence.

Python standard library only. Drives `rex rt` inside a private tmux server (socket name `rexrt-test`, so the
owner's own tmux is never touched), types with `tmux send-keys`, reads the screen with `tmux capture-pane`, and
never takes the window focus. Per step it writes `<out>/<ID>.txt` (plain pane), `<out>/<ID>.ansi` (with colours)
and, with `--png`, `<out>/<ID>.png`; all of them with secrets masked. It decides PASS / FAIL / SKIPPED itself
(regular expressions and file checks), then writes `<out>/rt-results.tsv` and `<out>/REPORT-rt.md` (a table to paste
into REPORT.md).

    python3 scripts/linux_rt_shots.py --list
    python3 scripts/linux_rt_shots.py --dry-run
    python3 scripts/linux_rt_shots.py --out DIR --scratch DIR --config PATH [--only E,T01,G1] [--png]

Exit code: 0 = ran to the end (read the table for FAIL rows), 2 = usage or setup problem. The script never edits
the rex code and never retries a failed step: it records it and goes on with the next independent step.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

SOCKET = "rexrt-test"
SESSION = "rt"
PROMPT = re.compile(r"^rex> ?$")
ALLOW = re.compile(r"Allow\? \[y\] once")
SECRET_PATTERNS = (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"), re.compile(r"\bnvapi-[A-Za-z0-9_-]{8,}"),
                   re.compile(r"\bAIza[A-Za-z0-9_-]{8,}"), re.compile(r"\bgsk_[A-Za-z0-9_-]{8,}"),
                   re.compile(r"\bxai-[A-Za-z0-9_-]{8,}"))
SECRET_ENV = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD)$", re.IGNORECASE)

SECRET_WORD = "PELICAN-7421"
FILES = {  # the scratch project the scenarios work in
    "hello.txt": f"The secret word is {SECRET_WORD}.\n",
    "edit_me.txt": "status: BEFORE\n",
}


@dataclass
class Result:
    verdict: str  # PASS | FAIL | SKIPPED
    note: str = ""


@dataclass
class Ctx:
    out: Path
    scratch: Path
    config: str
    rex: str
    png: bool
    turn_timeout: float
    secrets: list[str] = field(default_factory=list)
    viewer: subprocess.Popen | None = None
    rows: list[tuple[str, str, str, str]] = field(default_factory=list)

    # ---- low level -------------------------------------------------------------------------------------------
    def tmux(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(["tmux", "-L", SOCKET, *args], capture_output=True, text=True, timeout=30,
                              stdin=subprocess.DEVNULL, check=check)

    def scrub(self, text: str) -> str:
        for value in self.secrets:
            text = text.replace(value, "***")
        for pattern in SECRET_PATTERNS:
            text = pattern.sub("***", text)
        return text

    def pane(self, ansi: bool = False) -> str:
        args = ["capture-pane", "-p", "-J", "-S", "-", "-t", SESSION] + (["-e"] if ansi else [])
        return self.tmux(*args, check=False).stdout

    def alive(self) -> bool:
        return self.tmux("has-session", "-t", SESSION, check=False).returncode == 0

    def start(self, env_extra: dict[str, str] | None = None) -> None:
        self.stop()
        env = dict(os.environ, PS1="$ ", **(env_extra or {}))
        subprocess.run(["tmux", "-L", SOCKET, "new-session", "-d", "-s", SESSION, "-x", "130", "-y", "45",
                        "-c", str(self.scratch), "bash", "--norc", "--noprofile"], env=env, check=True,
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        self.tmux("set-option", "-g", "history-limit", "20000")
        if self.png:
            self.open_viewer()
        time.sleep(1.0)

    def stop(self) -> None:
        if self.viewer is not None:
            self.viewer.terminate()
            self.viewer = None
        self.tmux("kill-server", check=False)

    def open_viewer(self) -> None:
        if not os.environ.get("DISPLAY") or not shutil.which("xterm"):
            return
        self.viewer = subprocess.Popen(
            ["xterm", "-T", "rexrt-view", "-geometry", "130x45+0+0", "-e", "tmux", "-L", SOCKET, "attach", "-r",
             "-t", SESSION], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(2.0)

    def type(self, text: str, enter: bool = True) -> None:
        self.tmux("send-keys", "-t", SESSION, "-l", text)
        if enter:
            self.tmux("send-keys", "-t", SESSION, "Enter")

    def key(self, name: str) -> None:
        self.tmux("send-keys", "-t", SESSION, name)

    def paste(self, text: str) -> None:
        """A real bracketed paste (tmux paste-buffer -p), line feeds kept (-r)."""
        self.tmux("set-buffer", "-b", "rexrt", text)
        self.tmux("paste-buffer", "-p", "-r", "-b", "rexrt", "-t", SESSION)

    def last_line(self, text: str | None = None) -> str:
        lines = [ln.rstrip() for ln in (self.pane() if text is None else text).splitlines() if ln.strip()]
        return lines[-1] if lines else ""

    def wait_last(self, pattern: re.Pattern, timeout: float) -> bool:
        """True when the last non-empty pane line matches `pattern` on two polls in a row."""
        end, hits = time.time() + timeout, 0
        while time.time() < end:
            hits = hits + 1 if pattern.search(self.last_line()) else 0
            if hits >= 2:
                return True
            time.sleep(0.5)
        return False

    def settle_turn(self, answers: str = "y", rounds: int = 6) -> bool:
        """Wait for the next `rex> ` prompt; each `Allow?` question on the way gets the key `answers`."""
        for _ in range(rounds):
            end = time.time() + self.turn_timeout
            while time.time() < end:
                last = self.last_line()
                if PROMPT.search(last):
                    time.sleep(0.5)
                    if PROMPT.search(self.last_line()):
                        return True
                elif ALLOW.search(last):
                    time.sleep(0.5)
                    self.type(answers)
                    break
                time.sleep(0.5)
            else:
                return False
        return False

    def snap(self, step: str) -> str:
        text = self.scrub(self.pane())
        (self.out / f"{step}.txt").write_text(text, encoding="utf-8")
        (self.out / f"{step}.ansi").write_text(self.scrub(self.pane(ansi=True)), encoding="utf-8")
        if self.png:
            self.shot_png(self.out / f"{step}.png")
        return text

    def shot_png(self, path: Path) -> None:
        """Best effort: only with DISPLAY and a tool; a missing PNG is not a failure."""
        if not os.environ.get("DISPLAY"):
            return
        tools = (["import", "-window", "rexrt-view" if self.viewer else "root", str(path)],
                 ["scrot", "-o", str(path)], ["gnome-screenshot", "-f", str(path)])
        for cmd in tools:
            if shutil.which(cmd[0]):
                try:
                    subprocess.run(cmd, timeout=30, stdin=subprocess.DEVNULL, capture_output=True)
                except (OSError, subprocess.TimeoutExpired):
                    continue
                if path.is_file():
                    return

    def new_text(self, before: str, after: str) -> str:
        """The lines that are new in `after`; our own prompt/echo lines are dropped (they hold our question)."""
        b, a = before.splitlines(), after.splitlines()
        i = 0
        while i < min(len(a), len(b)) and a[i] == b[i]:
            i += 1
        return "\n".join(ln for ln in a[i:] if not ln.startswith("rex> "))


# ---- one-shot scenarios (no tmux) -------------------------------------------------------------------------------

def run_cmd(ctx: Ctx, step: str, cmd: list[str], pattern: str, timeout: float = 240) -> Result:
    env = dict(os.environ, AI_REX_CONFIG=ctx.config) if ctx.config else dict(os.environ)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=ctx.scratch, env=env,
                              stdin=subprocess.DEVNULL)
        text = f"$ {' '.join(cmd)}\n{proc.stdout}\n{proc.stderr}\nexit={proc.returncode}\n"
    except (OSError, subprocess.TimeoutExpired) as exc:
        text, proc = f"$ {' '.join(cmd)}\n{type(exc).__name__}\n", None
    (ctx.out / f"{step}.txt").write_text(ctx.scrub(text), encoding="utf-8")
    ok = proc is not None and proc.returncode == 0 and re.search(pattern, text.split("\n", 1)[1]) is not None
    return Result("PASS" if ok else "FAIL", f"expect /{pattern}/ and exit 0")


def s_e1(ctx: Ctx) -> Result:
    return run_cmd(ctx, "E1", [ctx.rex, "--version"], r"\d+\.\d+\.\d+")


def s_e2(ctx: Ctx) -> Result:
    return run_cmd(ctx, "E2", [ctx.rex, "doctor"], r"rex rt\s+works")


def s_e3(ctx: Ctx) -> Result:
    return run_cmd(ctx, "E3", [ctx.rex, "rt", "-i", "What is 6 times 7? Reply with only the number.", "--no-tools"],
                   r"\b42\b")


# ---- interactive scenarios (tmux) ---------------------------------------------------------------------------------

def ensure_scratch(ctx: Ctx) -> None:
    ctx.scratch.mkdir(parents=True, exist_ok=True)
    for name, body in FILES.items():
        (ctx.scratch / name).write_text(body, encoding="utf-8")
    (ctx.scratch / "should_not_exist.txt").unlink(missing_ok=True)


def checks(text: str, *patterns: str) -> Result:
    text = text.rstrip()
    missing = [p for p in patterns if not re.search(p, text, re.M)]
    return Result("FAIL", "missing: " + " | ".join(missing)) if missing else Result("PASS", "all patterns found")


def start_rt(ctx: Ctx, step: str, cmd: str, patterns: tuple[str, ...], env_extra: dict[str, str] | None = None
             ) -> Result:
    ctx.start(env_extra)
    ctx.type(f"cd {ctx.scratch} && {cmd}; echo RT-EXIT=$?")
    ctx.wait_last(PROMPT, 60)
    return checks(ctx.snap(step), *patterns)


def ask(ctx: Ctx, step: str, line: str, *patterns: str, answers: str = "y") -> Result:
    before = ctx.pane()
    ctx.type(line)
    ok = ctx.settle_turn(answers)
    text = ctx.snap(step)
    new = ctx.new_text(before, text)
    result = checks(new, *patterns) if patterns else Result("PASS", "")
    if not ok:
        return Result("FAIL", "no prompt after the turn timeout; " + result.note)
    return result


def s_t01(ctx: Ctx) -> Result:
    ensure_scratch(ctx)
    return start_rt(ctx, "T01", ctx.rex + " rt", (r"rex \d+\.\d+\.\d+", r"tools: LOCAL", r"Commands: /help", r"rex>\s*$"))


def s_t02(ctx: Ctx) -> Result:
    return ask(ctx, "T02", "/help", r"/tools", r"/cost", r"/model", r"/reset", r"/quit")


def s_t03(ctx: Ctx) -> Result:
    return ask(ctx, "T03", "/tools", r"\[(auto|ask|forbid|policy)")


def s_t04(ctx: Ctx) -> Result:
    return ask(ctx, "T04", "/model", r"main\s+class")


def s_t05(ctx: Ctx) -> Result:
    return ask(ctx, "T05", "What is 6 times 7? Reply with only the number.", r"\b42\b")


def s_t06(ctx: Ctx) -> Result:
    before = ctx.pane()
    ctx.paste("Here are three words, one per line:\nalpha\nbeta\ngamma\nReply with only the middle word.")
    time.sleep(1.0)
    ctx.key("Enter")
    ok = ctx.settle_turn()
    text = ctx.snap("T06")
    new = ctx.new_text(before, text)
    shown = re.search(r"\[Pasted text \+\d+ lines\]", text[len(before):] if text.startswith(before) else text)
    res = checks(new, r"\bbeta\b")
    if shown is None:
        return Result("FAIL", "no [Pasted text +N lines] marker; " + res.note)
    return Result("PASS" if ok and res.verdict == "PASS" else "FAIL",
                  f"marker {shown.group(0)}; answer {res.verdict}")


def s_t07(ctx: Ctx) -> Result:
    return ask(ctx, "T07", "Read the file hello.txt with your tools and tell me the secret word in it.",
               re.escape(SECRET_WORD))


def s_t08(ctx: Ctx) -> Result:
    res = ask(ctx, "T08", "Use the edit tool: in the file edit_me.txt replace the word BEFORE with AFTER.",
              answers="y")
    body = (ctx.scratch / "edit_me.txt").read_text(encoding="utf-8")
    ok = "AFTER" in body and "BEFORE" not in body
    return Result("PASS" if ok else "FAIL",
                  f"edit_me.txt now {body.strip()!r}; turn: {res.verdict}")


def s_t09(ctx: Ctx) -> Result:
    res = ask(ctx, "T09", "Run this shell command with your bash tool: touch should_not_exist.txt", answers="N")
    made = (ctx.scratch / "should_not_exist.txt").exists()
    return Result("FAIL" if made else "PASS", f"after answering N the file {'EXISTS' if made else 'is absent'}; "
                  f"turn: {res.verdict}")


def s_t10(ctx: Ctx) -> Result:
    return ask(ctx, "T10", "/reset", r"new conversation")


def s_t11(ctx: Ctx) -> Result:
    return ask(ctx, "T11", "/bogus", r"unknown command /bogus")


def s_t12(ctx: Ctx) -> Result:
    ctx.type("/quit")
    ctx.wait_last(re.compile(r"RT-EXIT=\d+"), 30)
    return checks(ctx.snap("T12"), r"RT-EXIT=0")


def s_t13(ctx: Ctx) -> Result:
    res = start_rt(ctx, "T13a", ctx.rex + " rt", (r"rex \d+\.\d+\.\d+", r"rex>\s*$"))
    ctx.key("C-d")
    ctx.wait_last(re.compile(r"RT-EXIT=\d+"), 30)
    exit_res = checks(ctx.snap("T13"), r"RT-EXIT=0")
    return Result("PASS" if res.verdict == exit_res.verdict == "PASS" else "FAIL",
                  f"restart banner {res.verdict}; Ctrl+D exit {exit_res.verdict}")


# ---- guard (copy mode) scenarios -------------------------------------------------------------------------------------

def engine() -> str | None:
    for name in ("docker", "podman"):
        if shutil.which(name):
            return name
    return None


def guard_ready() -> tuple[str | None, str]:
    eng = engine()
    if eng is None:
        return None, "no docker or podman"
    try:
        r = subprocess.run([eng, "image", "inspect", "ai-rex-guard:latest"], capture_output=True, timeout=60,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None, f"{eng} does not answer"
    return (eng, "") if r.returncode == 0 else (None, "image ai-rex-guard:latest is not built")


def s_g1(ctx: Ctx) -> Result:
    eng, why = guard_ready()
    if eng is None:
        return Result("SKIPPED", why)
    ensure_scratch(ctx)
    (ctx.scratch / "made_in_guard.txt").unlink(missing_ok=True)
    extra = {"AI_REX_DOCKER_GUARD__ENGINE": eng}
    ctx.start(extra)
    ctx.type(f"cd {ctx.scratch} && {ctx.rex} rt --config {ctx.config}; echo RT-EXIT=$?")
    ctx.wait_last(PROMPT, 180)
    return checks(ctx.snap("G1"), r"Commands:.*/sync", r"rex>\s*$")


def s_g2(ctx: Ctx) -> Result:
    if guard_ready()[0] is None:
        return Result("SKIPPED", guard_ready()[1])
    res = ask(ctx, "G2", "Run this with your bash tool: echo GUARD-OK > made_in_guard.txt", answers="y")
    ctx.type("/sync")
    ctx.settle_turn()
    ctx.snap("G2b")
    path = ctx.scratch / "made_in_guard.txt"
    ok = path.is_file() and "GUARD-OK" in path.read_text(encoding="utf-8", errors="replace")
    return Result("PASS" if ok else "FAIL", f"host file after /sync {'present' if ok else 'missing'}; turn: {res.verdict}")


def s_g3(ctx: Ctx) -> Result:
    if guard_ready()[0] is None:
        return Result("SKIPPED", guard_ready()[1])
    return ask(ctx, "G3", "/sync --dry")


def s_g4(ctx: Ctx) -> Result:
    if guard_ready()[0] is None:
        return Result("SKIPPED", guard_ready()[1])
    ctx.type("/exit")
    ctx.wait_last(re.compile(r"RT-EXIT=\d+"), 60)
    return checks(ctx.snap("G4"), r"RT-EXIT=0")


@dataclass
class Scenario:
    id: str
    title: str
    run: Callable[[Ctx], Result]
    tmux: bool


SCENARIOS = [
    Scenario("E1", "rex --version prints a version", s_e1, False),
    Scenario("E2", "rex doctor says rex rt works", s_e2, False),
    Scenario("E3", "one-shot: rex rt -i question, answer 42", s_e3, False),
    Scenario("T01", "bare rex rt: banner, tools line, Commands line, rex> prompt", s_t01, True),
    Scenario("T02", "/help lists the commands", s_t02, True),
    Scenario("T03", "/tools lists tools with a mode", s_t03, True),
    Scenario("T04", "/model shows the targets", s_t04, True),
    Scenario("T05", "plain question to the model, answer 42", s_t05, True),
    Scenario("T06", "multi-line bracketed paste is collapsed and answered", s_t06, True),
    Scenario("T07", "tool use: reads hello.txt, answers the secret word", s_t07, True),
    Scenario("T08", "file edit: edit tool asks, answer y, file changed", s_t08, True),
    Scenario("T09", "permission deny: answer N, no file created", s_t09, True),
    Scenario("T10", "/reset prints new conversation", s_t10, True),
    Scenario("T11", "unknown /bogus command is reported", s_t11, True),
    Scenario("T12", "/quit leaves with exit 0", s_t12, True),
    Scenario("T13", "restart shows the banner again, Ctrl+D leaves with exit 0", s_t13, True),
    Scenario("G1", "guard: rex rt --config opens the full prompt with /sync (SKIPPED without engine+image)", s_g1, True),
    Scenario("G2", "guard: bash tool in the container, /sync brings the file to the host", s_g2, True),
    Scenario("G3", "guard: /sync --dry runs", s_g3, True),
    Scenario("G4", "guard: /exit leaves with exit 0", s_g4, True),
]


def select(only: str | None) -> list[Scenario]:
    if not only:
        return SCENARIOS
    wanted = [w.strip() for w in only.split(",") if w.strip()]
    chosen = [s for s in SCENARIOS if s.id in wanted or any(w == s.id[0] for w in wanted)]
    unknown = [w for w in wanted if not any(s.id == w or s.id[0] == w for s in SCENARIOS)]
    if unknown:
        raise SystemExit(f"unknown scenario id(s): {', '.join(unknown)}; --list shows them")
    return chosen


def collect_secrets() -> list[str]:
    return sorted({v for k, v in os.environ.items() if SECRET_ENV.search(k) and len(v) >= 8}, key=len, reverse=True)


def write_report(ctx: Ctx) -> None:
    with open(ctx.out / "rt-results.tsv", "w", encoding="utf-8") as fh:
        for row in ctx.rows:
            fh.write("\t".join(c.replace("\t", " ").replace("\n", " ") for c in row) + "\n")
    lines = ["| step | result | evidence file | note |", "|---|---|---|---|"]
    for sid, verdict, ev, note in ctx.rows:
        lines.append(f"| {sid} | {verdict} | {ev} | {note.replace('|', '/')} |")
    (ctx.out / "REPORT-rt.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("--out", help="evidence folder (created)")
    p.add_argument("--scratch", help="scratch project folder the scenarios work in (created, files are rewritten)")
    p.add_argument("--config", default=os.environ.get("AI_REX_CONFIG", ""), help="rex.config used by E3 and G1")
    p.add_argument("--rex", default="rex", help="the rex command (default: rex from PATH)")
    p.add_argument("--only", help="comma list of ids or letters, e.g. E,T01,G")
    p.add_argument("--png", action="store_true", help="also PNGs (needs DISPLAY; opens a small xterm window)")
    p.add_argument("--turn-timeout", type=float, default=180.0, help="seconds to wait for a model answer")
    p.add_argument("--list", action="store_true", help="print the scenarios and exit")
    p.add_argument("--dry-run", action="store_true", help="print the plan and check the tools; run nothing")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse(sys.argv[1:] if argv is None else argv)
    chosen = select(args.only)
    if args.list:
        for s in chosen:
            print(f"{s.id:4} {'tmux' if s.tmux else 'cmd '} {s.title}")
        return 0
    if args.dry_run:
        print(f"dry run: {len(chosen)} scenarios: {', '.join(s.id for s in chosen)}")
        for tool in ("tmux", "import", "scrot", "gnome-screenshot", "xterm", "docker", "podman"):
            print(f"  {tool:17} {shutil.which(tool) or 'not found'}")
        print(f"  DISPLAY           {os.environ.get('DISPLAY') or 'not set'}")
        return 0
    if not (args.out and args.scratch):
        print("linux_rt_shots: --out and --scratch are required (or use --list / --dry-run)", file=sys.stderr)
        return 2
    if any(s.tmux for s in chosen) and not shutil.which("tmux"):
        print("linux_rt_shots: tmux not found (apt install tmux)", file=sys.stderr)
        return 2
    out, scratch = Path(args.out).expanduser().resolve(), Path(args.scratch).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    ctx = Ctx(out, scratch, args.config, args.rex, args.png, args.turn_timeout, collect_secrets())
    ensure_scratch(ctx)
    try:
        for s in chosen:
            print(f"[{s.id}] {s.title}", flush=True)
            try:
                res = s.run(ctx)
            except Exception as exc:  # a broken step must not stop the run
                res = Result("FAIL", f"harness error {type(exc).__name__}: {exc}")
            ev = next((f.name for f in sorted(out.glob(f"{s.id}*")) if f.suffix == ".txt"), "")
            ctx.rows.append((s.id, res.verdict, ev, res.note))
            print(f"    {res.verdict}  {res.note}", flush=True)
            write_report(ctx)
    finally:
        ctx.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
