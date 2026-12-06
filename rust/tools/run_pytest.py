#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Run pytest the kit's way: the outcome comes from signed records, never from a file the tests could write. KIT-OWNED.

What and why: red-team 4 (2026-12-05, 200 attempts, 34 accepted) showed that tests can find the JUnit path pytest
writes to (getattr(pytestconfig.option, "xml" + "path"), a gc walk, sys._getframe), write a passing file there and
leave the process with getattr(os, "_exit") or ctypes, so a JUnit file written by the pytest process proves
nothing. Ported from the kiko kit (lib-kit/tools/run_unittest.py at 50929ba), this file is a PARENT and a CHILD:
  parent  deletes OUT, makes two pipes, starts the child (`<this python> -I|-P run_pytest.py --child -- ARGS`)
          and hands it the result pipe's name and a random per-run key on its stdin (never env or argv; the child
          then puts the null device on fd 0, so no test reads them and sys.argv names no pipe). The
          child runs pytest.main(ARGS) with a small plugin (a function-local object, not importable) that sends,
          over the second pipe, one record per event, each line signed with HMAC-SHA256(key): the plan (the
          collected node ids) first, one record per test phase (setup/call/teardown: outcome, xfail, failure type
          = the exception's module.qualname, e.g. builtins.AssertionError), collection errors, and an end record
          (pytest.main's exit code and pytest's own failed count) last. The parent relays the child's output with
          "> " in front (no line the tests print can start like a parent line), checks the stream (every line
          signed, plan first, end last, every planned test with its phases, no duplicates, pytest's failed count
          = the failed records, the child's exit code = the end record's code = what the records say: 0 only if
          no test failed or errored) and only then, after the child exited, writes OUT (JUnit XML,
          <failure type="..."> from the signed records) and prints its last line
          "RUN_PYTEST: tests=T passed=P failed-or-error=B other=O code=C sha256=<sha256 of OUT>" (other = skips and
          xfails, judged by check_junit.py: never allowed in a check line). check.sh / base-gate.sh hand
          that sha256 to check_junit.py, so a file rewritten afterwards is RED. A missing, unsigned, short or
          contradicting record set = RED (a "kit.runner" error case in OUT, exit 1).
  child   reads the key and the pipe name from stdin, replaces stdin with the null device, makes the result pipe
          non-inheritable (a subprocess the tests start does not get it), installs two guards (red-team 7: a
          sourceless .pyc next to a test ran code no rule had read) - an audit hook that refuses writing an
          importable file (.py, .pyc, .pyd, .so, .pth, .zip, ... or anything in __pycache__) below the repo or a
          sys.path entry, and a sys.meta_path finder that refuses any module from the repo that is not a .py source
          (sourceless .pyc, extension module, zip) - and runs pytest.main (started with -B: no bytecode cache is
          written). Its exit code is pytest.main's return value.
Usage:  $REX_PY -I rust/tools/run_pytest.py --junitxml OUT [--child-flag -I|-P] -- PYTEST_ARGS...
(--child-flag: how the child python starts; -I by default (check.sh), -P for the base gate.)
Exit 0 only if the stream was clean, no test failed or errored and at least one passed.
Known limit, by design (rust/HANDOFF.md section 7, "Why the key stays in the test process"): code running inside
the child (a test, a conftest, product code it imports) shares the process with the plugin; with a reflection
route it can find the key in memory and forge records. No channel design removes that (an unsigned channel or an
exit-status verdict needs even less to forge), so the kit closes the routes instead: G2 (check_allow.py,
check_reach.py: what a test can reach is resolved, not listed) and the mutation gate's wrong-but-plausible mutants
(a forgery must recognise the exact wrong value to survive them). The parent itself is standard library only (the
child needs pytest from the dev venv).
"""
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

GRACE = 15          # seconds to wait for the pipes to close after the child exited (a left-behind process = RED)


# ---- shared ---------------------------------------------------------------------------------------------------
def _sign(key: bytes, payload: bytes) -> bytes:
    return hmac.new(key, payload, hashlib.sha256).hexdigest().encode()


def _inherit(fds: list[int]) -> tuple[dict, list[str]]:
    """Popen keyword arguments that pass exactly these fds to the child, and their names for its argv."""
    if os.name != "nt":
        return {"pass_fds": tuple(fds), "close_fds": True}, [str(f) for f in fds]
    import msvcrt
    handles = [msvcrt.get_osfhandle(f) for f in fds]
    for h in handles:
        os.set_handle_inheritable(h, True)
    info = subprocess.STARTUPINFO()
    info.lpAttributeList = {"handle_list": handles}
    return {"startupinfo": info, "close_fds": True}, [str(h) for h in handles]


def _open_inherited(name: str, flags: int) -> int:
    if os.name != "nt":
        fd = int(name)
    else:
        import msvcrt
        fd = msvcrt.open_osfhandle(int(name), flags)
    os.set_inheritable(fd, False)
    return fd


# ---- child ----------------------------------------------------------------------------------------------------
_ASSERT = AssertionError      # bound when this file is loaded, before any test or product code runs
ASSERT_TYPE, RAISES_TYPE = "builtins.AssertionError", "kit.pytest-raises"


def _frame_files(tb) -> list[str]:
    out = []
    while tb is not None:
        out.append(os.path.normcase(os.path.realpath(tb.tb_frame.f_code.co_filename)))
        tb = tb.tb_next
    return out


def _typename(excinfo, test_file: str, failed_type: type) -> str:
    """Failure type for the signed record, by class IDENTITY and origin, never by a name the class carries:
    ASSERT_TYPE only for exactly AssertionError (no subclass) raised in a frame of the test file itself (its own
    assert, not a product or helper module); RAISES_TYPE for exactly pytest's Failed (pytest.raises "DID NOT RAISE",
    pytest.approx) with a test-file frame on the way; anything else is "other:<module.qualname>"."""
    if excinfo is None:
        return ""
    t, files = type(excinfo.value), _frame_files(excinfo.tb)
    mine = os.path.normcase(os.path.realpath(test_file))
    if t is _ASSERT and files and files[-1] == mine:
        return ASSERT_TYPE
    if t is failed_type and mine in files:
        return RAISES_TYPE
    return f"other:{t.__module__}.{t.__qualname__}"


def _handover() -> tuple[bytes, str]:
    """Read '<result pipe name> <key hex>' from stdin (the parent's key pipe), then put the null device on fd 0:
    neither the key nor the result pipe's name is ever in argv or the environment (red-team 6 read sys.argv)."""
    raw = b""
    while chunk := os.read(0, 4096):
        raw += chunk
    nul = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nul, 0)
    os.close(nul)
    name, _, hexkey = raw.decode().partition(" ")
    return bytes.fromhex(hexkey.strip()), name


# ---- child: no new code files (red-team 7) ---------------------------------------------------------------------
# What the static rules judge must be what runs: a test or product module may not create an importable file where
# Python would import it (the repo, any sys.path entry), and nothing importable from there may be sourceless (a
# committed or planted .pyc, .pyd/.so, a zip). An audit hook cannot be removed once added; the import guard sits in
# sys.meta_path, which no test or product file may name (check_allow INTROSPECT).
IMPORTABLE = (".py", ".pyw", ".pyc", ".pyo", ".pyd", ".so", ".pth", ".zip", ".egg", ".whl", ".pyz")
WRITE_BITS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
WRITE_EVENTS = {"open": 0, "os.rename": 1, "os.link": 1, "os.symlink": 1, "shutil.copyfile": 1}


def _under(path: str, roots: list[str]) -> bool:
    for r in roots:
        try:
            if os.path.commonpath([path, r]) == r:
                return True
        except ValueError:          # another drive (Windows)
            continue
    return False


def _install_guards() -> None:
    import importlib.machinery as mach
    cwd = os.path.normcase(os.path.realpath(os.getcwd()))
    venv = [os.path.normcase(os.path.realpath(p)) for p in {sys.prefix, sys.exec_prefix, sys.base_prefix}]
    busy = []

    def roots() -> list[str]:
        return [cwd] + [os.path.normcase(os.path.realpath(p or ".")) for p in list(sys.path) if isinstance(p, str)]

    def audit(event: str, args: tuple) -> None:
        at = WRITE_EVENTS.get(event)
        if at is None or busy or len(args) <= at or isinstance(args[at], int):
            return
        if event == "open" and not (isinstance(args[2], int) and args[2] & WRITE_BITS) and \
                not (isinstance(args[1], str) and set(args[1]) & set("wax+")):
            return
        busy.append(1)
        try:
            p = os.path.normcase(os.path.realpath(os.path.join(cwd, os.fsdecode(args[at]))))
            code = p.endswith(IMPORTABLE) or "__pycache__" in p.split(os.sep)
            if code and _under(p, roots()):
                raise PermissionError(f"kit: the tests may not write an importable file ({p}): code the static "
                                      f"rules never saw")
        finally:
            busy.clear()

    class _SourceOnly:
        @staticmethod
        def find_spec(name, path=None, target=None):
            spec = mach.PathFinder.find_spec(name, path)
            origin = os.path.normcase(os.path.realpath(spec.origin)) if spec and spec.has_location else ""
            if origin and type(spec.loader) is not mach.SourceFileLoader and _under(origin, [cwd]) and \
                    not _under(origin, venv):
                raise ImportError(f"kit: {name} would load {origin}: from the repo only .py sources are imported")
            return None
    sys.addaudithook(audit)
    sys.meta_path.insert(0, _SourceOnly())


def child(args: list[str]) -> int:
    key, res_name = _handover()
    res_fd = _open_inherited(res_name, os.O_WRONLY)
    _install_guards()

    def send(obj: dict) -> None:
        payload = json.dumps(obj, sort_keys=True).encode()
        data = _sign(key, payload) + b" " + payload + b"\n"
        while data:
            data = data[os.write(res_fd, data):]

    import pytest
    failed_type = pytest.fail.Exception

    def make_plugin():
        types: dict[tuple[str, str], str] = {}
        seen = {"testsfailed": -1}

        class _KitRecords:
            def pytest_collectreport(self, report):
                if report.failed:
                    send({"t": "collerr", "id": report.nodeid, "detail": str(report.longrepr)[-2000:]})

            def pytest_collection_finish(self, session):
                send({"t": "plan", "tests": [i.nodeid for i in session.items]})

            @pytest.hookimpl(tryfirst=True)
            def pytest_runtest_makereport(self, item, call):
                if call.excinfo is not None:
                    types[(item.nodeid, call.when)] = _typename(call.excinfo, str(item.path), failed_type)
                return None          # the report itself is made by pytest

            @pytest.hookimpl(tryfirst=True)
            def pytest_runtest_logreport(self, report):
                outcome, typ = report.outcome, types.get((report.nodeid, report.when), "")
                if outcome == "passed" and typ and not hasattr(report, "wasxfail"):
                    outcome = "failed"       # an exception was raised but the report says passed: a hook changed it
                send({"t": "rep", "id": report.nodeid, "when": report.when, "outcome": outcome,
                      "xfail": hasattr(report, "wasxfail"), "type": typ,
                      "detail": (str(report.longrepr)[-2000:] if report.longrepr else "")})

            def pytest_sessionfinish(self, session, exitstatus):
                seen["testsfailed"] = int(session.testsfailed)
        return _KitRecords(), seen

    plugin, seen = make_plugin()
    code = int(pytest.main(args, plugins=[plugin]))
    send({"t": "end", "code": code, "testsfailed": seen["testsfailed"]})
    os.close(res_fd)
    return code


# ---- parent ---------------------------------------------------------------------------------------------------
def _outcome(reps: list[dict]) -> tuple[str, str, str]:
    """(kind, failure type, detail) of one test from its phase records; kind: pass/failure/error/skipped/xfail."""
    by = {}
    for r in reps:
        if r.get("when") in by:
            return "error", "kit.runner", f"two {r.get('when')} records"
        by[r.get("when")] = r
    setup, call, down = by.get("setup"), by.get("call"), by.get("teardown")
    if setup is None or down is None:
        return "error", "kit.runner", "no setup/teardown record (the test process ended early or lost results)"
    worst = ("pass", "", "")
    if setup["outcome"] == "failed":
        worst = ("error", setup.get("type") or "?", setup.get("detail", ""))
    elif setup["outcome"] == "skipped":
        worst = ("xfail" if setup.get("xfail") else "skipped", "", setup.get("detail", ""))
    elif call is None:
        return "error", "kit.runner", "no call record after a passed setup"
    elif call.get("xfail"):
        worst = ("xfail", call.get("type", ""), "xfail/xpass is never a pass (N18)")
    elif call["outcome"] == "failed":
        worst = ("failure", call.get("type") or "?", call.get("detail", ""))
    elif call["outcome"] == "skipped":
        worst = ("skipped", "", call.get("detail", ""))
    if down["outcome"] == "failed" and worst[0] in ("pass", "skipped", "xfail", "failure"):
        worst = ("error", down.get("type") or "?", down.get("detail", ""))
    return worst


def judge(records: list[dict], bad: list[str], code: int):
    """(outcomes [(nodeid, kind, type, detail)], stream problems) from the child's records and exit code."""
    problems = list(bad)
    plans = [r for r in records if r.get("t") == "plan"]
    ends = [r for r in records if r.get("t") == "end"]
    first = next((r for r in records if r.get("t") != "collerr"), {})
    if len(plans) != 1 or first.get("t") != "plan":
        problems.append("no single test plan before the results (the test process died while collecting?)")
    if len(ends) != 1 or not records or records[-1].get("t") != "end":
        problems.append("no end record as the last record (the test process ended early, e.g. os._exit)")
    plan = plans[0].get("tests", []) if plans else []
    if len(set(plan)) != len(plan):
        problems.append("duplicate node ids in the plan")
    reps: dict[str, list[dict]] = {}
    for r in records:
        if r.get("t") == "rep":
            reps.setdefault(r.get("id", ""), []).append(r)
    outcomes = [(c.get("id") or "collect", "error", "collection", c.get("detail", ""))
                for c in records if c.get("t") == "collerr"]
    for nodeid in plan:
        outcomes.append((nodeid, *_outcome(reps.pop(nodeid, []))))
    outcomes += [(i, "error", "kit.runner", "result for a test that was not planned") for i in reps]
    failed = sum(1 for r in records if r.get("t") == "collerr" or
                 (r.get("t") == "rep" and r.get("outcome") == "failed" and not r.get("xfail")))
    clean = bool(plan) and all(o[1] in ("pass", "skipped", "xfail") for o in outcomes)   # pytest's exit-0 cases
    if ends:
        e = ends[0]
        if e.get("code") != code:
            problems.append(f"the test process exited with {code} but pytest returned {e.get('code')}")
        if e.get("testsfailed") != failed:
            problems.append(f"pytest counted {e.get('testsfailed')} failed, the records show {failed}")
    if clean and code != 0:
        problems.append(f"every test passed but the test process exited with {code}")
    if not clean and code == 0:
        problems.append("a test did not pass but the test process exited with 0 (exit status tampered)")
    return outcomes, problems


def _case_names(nodeid: str) -> tuple[str, str]:
    """pytest's JUnit naming: classname = file without .py ('/' -> '.') plus classes, name = the last part."""
    parts = nodeid.split("::")
    path = parts[0][:-3] if parts[0].endswith(".py") else parts[0]
    cls = ".".join([path.replace("/", ".")] + parts[1:-1]) if len(parts) > 1 else "collect"
    return cls, parts[-1] if len(parts) > 1 else parts[0]


def write_xml(out: Path, outcomes, problems) -> str:
    suites = ET.Element("testsuites")
    suite = ET.SubElement(suites, "testsuite", name="pytest")
    rows = list(outcomes)
    if problems:
        rows.append(("kit::runner", "error", "kit.runner", "; ".join(problems)))
    counts = {"failure": 0, "error": 0, "skipped": 0}
    for nodeid, kind, typ, detail in rows:
        cls, name = _case_names(nodeid)
        case = ET.SubElement(suite, "testcase", classname=cls, name=name)
        tag = {"xfail": "skipped"}.get(kind, kind)
        if tag in counts:
            counts[tag] += 1
            ET.SubElement(case, tag, type=typ, message=(detail.strip().splitlines() or [""])[-1][:200]).text = detail
    for k, attr in (("failure", "failures"), ("error", "errors"), ("skipped", "skipped")):
        suite.set(attr, str(counts[k]))
    suite.set("tests", str(len(rows)))
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + f".{os.getpid()}.tmp")
    ET.ElementTree(suites).write(tmp, encoding="utf-8", xml_declaration=True)
    data = tmp.read_bytes()
    os.replace(tmp, out)
    return hashlib.sha256(data).hexdigest()


def _relay(stream) -> None:
    for line in iter(stream.readline, b""):
        sys.stdout.write("> " + line.decode("utf-8", "replace").rstrip("\r\n") + "\n")
        sys.stdout.flush()


def _collect(fd: int, sink: list[bytes]) -> None:
    with os.fdopen(fd, "rb") as f:
        while chunk := f.read(65536):
            sink.append(chunk)


def _records(chunks: list[bytes], key: bytes, bad: list[str]) -> list[dict]:
    records = []
    for raw in b"".join(chunks).split(b"\n"):
        if not raw:
            continue
        tag, _, payload = raw.partition(b" ")
        if not hmac.compare_digest(tag, _sign(key, payload)):
            bad.append("a result record without the run's key (written by test code?)")
            continue
        records.append(json.loads(payload))
    return records


def parent(out: Path, flag: str, args: list[str]) -> int:
    out.unlink(missing_ok=True)
    key = secrets.token_bytes(32)
    bad: list[str] = []
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import proctree                   # kit module next to this file (parent only; the child never imports it)
    tree = proctree.Watch()           # before the child: every descendant of it is watched (job / subreaper)
    if not tree.ok:
        bad.append(f"cannot watch the processes the tests start ({tree.why})")
    res_r, res_w = os.pipe()
    key_r, key_w = os.pipe()
    kw, names = _inherit([res_w])
    cmd = [sys.executable, flag, "-B", str(Path(__file__).resolve()), "--child", "--", *args]   # -B: no .pyc written
    proc = subprocess.Popen(cmd, stdin=key_r, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            **kw, **tree.popen_kw())
    os.close(res_w)
    os.close(key_r)
    os.write(key_w, f"{names[0]} {key.hex()}".encode())
    os.close(key_w)
    chunks: list[bytes] = []
    threads = [threading.Thread(target=_relay, args=(proc.stdout,), daemon=True),
               threading.Thread(target=_collect, args=(res_r, chunks), daemon=True)]
    for t in threads:
        t.start()
    code = proc.wait()
    left = tree.survivors(proc.pid)   # D: a descendant alive after the test process ended = RED, then killed
    if left:
        bad.append(f"{len(left)} process(es) started by the tests outlived the test process (pids {left[:5]}; "
                   f"killed): a detached child can act after the verdict")
        tree.kill(proc.pid, left)
    for t in threads:
        t.join(GRACE)
        if t.is_alive():
            bad.append("a process left behind by the tests still holds the test output or result pipe")
    records = _records(chunks, key, bad)
    outcomes, problems = judge(records, sorted(set(bad)), code)
    sha = write_xml(out, outcomes, problems)
    for p in problems:
        print(f"ERROR: runner: {p}")
    passed = sum(1 for o in outcomes if o[1] == "pass")
    nbad = sum(1 for o in outcomes if o[1] in ("failure", "error")) + (1 if problems else 0)
    other = len(outcomes) - passed - sum(1 for o in outcomes if o[1] in ("failure", "error"))
    # no "skipped" word on this line (the N18 output-marker scan); skips and xfails are judged by check_junit.py
    print(f"RUN_PYTEST: tests={len(outcomes)} passed={passed} failed-or-error={nbad} other={other} code={code} "
          f"sha256={sha}")
    return 0 if passed >= 1 and nbad == 0 else 1


USAGE = "usage: run_pytest.py --junitxml OUT [--child-flag -I|-P] -- PYTEST_ARGS..."


def main(argv: list[str]) -> int:
    args = argv[1:]
    if len(args) >= 2 and args[0] == "--child" and args[1] == "--":
        return child(args[2:])
    if len(args) < 3 or args[0] != "--junitxml":
        print(USAGE)
        return 2
    out, flag, rest = Path(args[1]), "-I", args[2:]
    if rest[:1] == ["--child-flag"]:
        if len(rest) < 2 or rest[1] not in ("-I", "-P"):
            print(USAGE)
            return 2
        flag, rest = rest[1], rest[2:]
    if rest[:1] != ["--"] or len(rest) < 2:
        print(USAGE)
        return 2
    return parent(out, flag, rest[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
