# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Record and replay wire transcripts of ``python -m runtime --jsonl`` and ``--acp`` (stdlib only).

A transcript is a JSONL file: a header line, then ``{"in": msg}`` (client to engine) and ``{"out": msg}`` (engine
to client) lines in wire order, then ``{"exit": code}``. Replay starts the engine against a scripted mock model,
sends each ``in`` message (or ``in_raw`` line), reads exactly the ``out`` messages recorded after it and compares
them; the final ``llm_requests`` row pins what the engine sent to the model (model, tool names, message roles). Unstable
values (ports, folders, random ids, timings, token counts, version) are replaced by placeholders on both sides;
see ``Normaliser``. See README.md in this folder.
"""
from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
from pathlib import Path

from contract_mock_llm import MockLLM

REPO = Path(__file__).resolve().parents[2]
TRANSCRIPTS = Path(__file__).resolve().parent / "transcripts"
READ_TIMEOUT = 60.0
_ID_PATTERNS = (("sess", re.compile(r"sess_[0-9a-f]{12}")), ("msg", re.compile(r"msg_[0-9a-f]{8}")),
                ("call", re.compile(r"call_[0-9a-f]{8}_\d+")))


def _variants(path: Path) -> list[str]:
    raw = str(path)
    return [raw, raw.replace("\\", "\\\\"), raw.replace("\\", "/")]


class Normaliser:
    """Maps one run's unstable values to placeholders (``<CWD>``, ``sess_<1>`` ...) and back."""

    def __init__(self, home: Path, work: Path, port: int) -> None:
        self.plain = [(v, "<HOME>") for v in _variants(home)] + [(v, "<CWD>") for v in _variants(work)]
        self.plain.sort(key=lambda pair: -len(pair[0]))
        self.plain.append((f"127.0.0.1:{port}", "127.0.0.1:<PORT>"))
        self.ids: dict[str, str] = {}
        self.back: dict[str, str] = {"<CWD>": str(work), "<HOME>": str(home)}

    def text(self, raw: str) -> str:
        for old, new in self.plain:
            raw = raw.replace(old, new)
        for name, pattern in _ID_PATTERNS:
            raw = pattern.sub(lambda m, n=name: self._placeholder(n, m.group(0)), raw)
        return raw

    def _placeholder(self, name: str, value: str) -> str:
        if value not in self.ids:
            count = sum(1 for k in self.ids.values() if k.startswith(name + "_<"))
            self.ids[value] = f"{name}_<{count + 1}>"
            self.back[self.ids[value]] = value
        return self.ids[value]

    def message(self, msg: dict) -> dict:
        """Normalised copy of one wire message (fields that vary per run or per platform are fixed)."""
        out = json.loads(self.text(json.dumps(msg, ensure_ascii=False)))
        _fix_values(out)
        return out

    def restore(self, msg: dict) -> dict:
        """A recorded message with the placeholders of this run's ids put back (what to send)."""
        raw = json.dumps(msg, ensure_ascii=False)
        for placeholder, value in self.back.items():
            raw = raw.replace(placeholder, json.dumps(value)[1:-1])
        return json.loads(raw)


def _fix_values(node: object) -> None:
    if isinstance(node, list):
        for item in node:
            _fix_values(item)
        return
    if not isinstance(node, dict):
        return
    kind = node.get("type")
    for key in list(node):
        if key in ("ms", "size"):
            node[key] = 0
        elif key == "when" and isinstance(node[key], str):
            node[key] = "<TIME>"
        elif key == "version" and isinstance(node[key], str):
            node[key] = "<VERSION>"
        elif key == "preview" and isinstance(node[key], str):
            node[key] = re.sub(r'"shell": "[^"]*"', '"shell": "<SHELL>"', node[key])
        elif kind == "usage" and key in ("turn", "session"):
            node[key] = {k: 0 for k in node[key]}
        elif kind == "context" and key in ("used", "percent"):
            node[key] = 0
        else:
            _fix_values(node[key])


class Engine:
    """The engine under test as a child process with line readers."""

    def __init__(self, argv: list[str], home: Path, work: Path, llm_url: str) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("RUNTIME_", "AI_REX_", "LITELLM_"))}
        env.update(PYTHONPATH=str(REPO), HOME=str(home), USERPROFILE=str(home), AI_REX_NO_DISCOVER="1",
                   AI_REX_LITELLM__BASE_URL=llm_url, AI_REX_LITELLM__API_KEY="dummy",
                   AI_REX_LITELLM__MODEL="fake-model", PYTHONUTF8="1")
        self.proc = subprocess.Popen([sys.executable, "-P", *argv], cwd=work, env=env, text=True, bufsize=1,
                                     encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE)
        self.lines: queue.Queue = queue.Queue()
        self.stderr: list[str] = []
        threading.Thread(target=self._pump, daemon=True).start()
        threading.Thread(target=self._pump_err, daemon=True).start()

    def _pump(self) -> None:
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def _pump_err(self) -> None:
        for line in self.proc.stderr:
            self.stderr.append(line.rstrip())

    def send(self, msg: dict) -> None:
        self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def send_raw(self, line: str) -> None:
        """One input line exactly as given (not JSON-encoded): for the error-path scenarios."""
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def read(self) -> dict | None:
        """The next JSON message of the engine; None at end of output. Anything that is not JSON fails."""
        line = self.lines.get(timeout=READ_TIMEOUT)
        if line is None:
            return None
        return json.loads(line)

    def close_stdin(self) -> None:
        try:
            self.proc.stdin.close()
        except OSError:
            pass

    def close(self) -> int:
        self.close_stdin()
        try:
            return self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            return -9


def matches(msg: dict, pattern: dict) -> bool:
    """True when every key of ``pattern`` is in ``msg`` with an equal value (dicts match as subsets)."""
    for key, want in pattern.items():
        got = msg.get(key) if isinstance(msg, dict) else None
        if isinstance(want, dict) and isinstance(got, dict):
            if not matches(got, want):
                return False
        elif got != want:
            return False
    return True


def llm_requests(llm: MockLLM, norm: Normaliser) -> list[dict]:
    """What the engine sent to the model, reduced to what the contract pins: model, tool names, message roles."""
    out = []
    for body in llm.requests:
        tools = [(t.get("function") or {}).get("name") for t in body.get("tools") or []]
        roles = [m.get("role") for m in body.get("messages") or []]
        out.append({"model": norm.text(str(body.get("model"))), "tools": tools, "roles": roles})
    return out


def acp_notes(engine: Engine, norm: Normaliser) -> list[str]:
    """The ai-rex-acp log lines on stderr that explain a decision (sorted: thread order is not wire order)."""
    keep = [norm.text(line) for line in engine.stderr if line.startswith("ai-rex-acp:") and "permission" in line]
    return sorted(keep)


class Sandbox:
    """A home and a work folder for one test, kept apart from the checkout."""

    def __init__(self, root: Path) -> None:
        self.home, self.work = root / "home", root / "work"
        self.home.mkdir(exist_ok=True)
        self.work.mkdir(exist_ok=True)
        self.home, self.work = self.home.resolve(), self.work.resolve()


def start(header: dict, box: Sandbox) -> tuple[Engine, MockLLM, Normaliser]:
    llm = MockLLM(header["llm"])
    engine = Engine(header["argv"], box.home, box.work, llm.url)
    return engine, llm, Normaliser(box.home, box.work, llm.port)


def read_transcript(path: Path) -> tuple[dict, list[dict]]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows[0], rows[1:]


def replay(path: Path, box: Sandbox) -> list[str]:
    """Run the transcript against today's engine; returns a list of differences (empty = identical)."""
    header, rows = read_transcript(path)
    engine, llm, norm = start(header, box)
    diffs: list[str] = []
    try:
        diffs = _replay_rows(rows, engine, norm)
        code = engine.close()
        want = next((r["exit"] for r in rows if "exit" in r), None)
        if want is not None and code != want:
            diffs.append(f"exit code {code}, recorded {want}")
        want_req = next((r["llm_requests"] for r in rows if "llm_requests" in r), None)
        if want_req is not None and llm_requests(llm, norm) != want_req:
            diffs.append(f"model requests {llm_requests(llm, norm)!r}\n   recorded       {want_req!r}")
        if "stderr" in header:
            got = acp_notes(engine, norm)
            if got != header["stderr"]:
                diffs.append(f"stderr notes {got!r} != {header['stderr']!r}")
    finally:
        engine.proc.kill()
        llm.close()
    return diffs


def _replay_rows(rows: list[dict], engine: Engine, norm: Normaliser) -> list[str]:
    diffs: list[str] = []
    for row in rows:
        if "in" in row:
            engine.send(norm.restore(row["in"]))
        elif "in_raw" in row:
            engine.send_raw(row["in_raw"])
        elif "close" in row:
            engine.close_stdin()
        elif "out" in row:
            got = engine.read()
            got = None if got is None else norm.message(got)
            if got != row["out"]:
                diffs.append(f"recorded {row['out']!r}\n   got      {got!r}")
                break  # after the first difference the rest only repeats the noise
    return diffs


def record(header: dict, steps: list[tuple], box: Sandbox, out_path: Path) -> None:
    """Run a scenario (``("send", msg)``, ``("until", pattern)``, ``("eof",)``) and write its transcript."""
    engine, llm, norm = start(header, box)
    rows: list[dict] = []
    try:
        for step in steps:
            if step[0] == "send":
                rows.append({"in": step[1]})
                engine.send(norm.restore(step[1]))
            elif step[0] == "raw":
                rows.append({"in_raw": step[1]})
                engine.send_raw(step[1])
            elif step[0] == "until":
                _record_until(engine, norm, step[1], rows)
            elif step[0] == "eof":
                rows.append({"close": True})
                engine.close_stdin()
                _record_until(engine, norm, None, rows)
        rows.append({"exit": engine.close()})
        rows.append({"llm_requests": llm_requests(llm, norm)})
        header = dict(header)
        if header.pop("record_stderr", False):
            header["stderr"] = acp_notes(engine, norm)
    finally:
        engine.proc.kill()
        llm.close()
    lines = [header, *rows]
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in lines)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:  # LF on every platform: stable diffs
        fh.write(text)


def _record_until(engine: Engine, norm: Normaliser, pattern: dict | None, rows: list[dict]) -> None:
    while True:
        msg = engine.read()
        if msg is None:
            return
        rows.append({"out": norm.message(msg)})
        if pattern is not None and matches(rows[-1]["out"], pattern):
            return
