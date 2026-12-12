#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Run pytest the kit's way: the outcome comes from signed records, never from a file the tests could write. KIT-OWNED.

What and why: red-team 4 (2026-12-05, 200 attempts, 34 accepted) found pytest's JUnit path (getattr, gc walk,
sys._getframe), wrote a passing file there and left with os._exit, so a JUnit file written by the pytest process
proves nothing. Ported from the kiko kit (lib-kit/tools/run_unittest.py at 50929ba); a PARENT and a CHILD:
  parent  deletes OUT, makes two pipes, starts the child (`<this python> -I|-P run_pytest.py --child -- ARGS`)
          and hands it the result pipe's name and a random per-run key on its stdin (never env or argv; the child
          then puts the null device on fd 0). The child runs pytest.main(ARGS) with a function-local plugin that
          sends, over the second pipe, one HMAC-SHA256(key)-signed record per event: the plan (collected node ids)
          first, one per test phase (outcome, xfail, failure type = the exception's module.qualname), collection
          errors, and an end record (pytest.main's exit code and failed count) last. The parent relays the child's
          output with "> " in front, checks the stream (every line signed, plan first, end last, every planned test
          with its phases, no duplicates, failed count = failed records, child exit code = end record's code = what
          the records say) and only after the child exited writes OUT (JUnit XML from the signed records) and
          prints "RUN_PYTEST: tests=T passed=P failed-or-error=B other=O code=C sha256=<sha256 of OUT>" (other =
          skips and xfails, never allowed in a check line); check.sh / base-gate.sh hand that sha256 to
          check_junit.py. A missing, unsigned, short or contradicting record set = RED ("kit.runner" error, exit 1).
          Judging and the XML live in runner_judge.py (parent only). Subtest records (pytest >= 9: self.subTest,
          the subtests fixture) carry sub=true and fold into their test: a failed subtest = a failed test.
  child   reads key and pipe name from stdin, puts the null device on fd 0, makes the result pipe non-inheritable,
          installs two guards (red-team 7: a sourceless .pyc ran code no rule had read): an audit hook refusing to
          write an importable file (.py, .pyc, .pyd, .so, .pth, .zip, __pycache__/...) below the repo or a sys.path
          entry, and a meta_path finder refusing a non-source module from the repo; runs pytest.main (python -B).
  overlay (--overlay, mutants.py only; red-team 7 S03/S04 forged only while open(__file__) held the original text)
          the parent reads {repo path: marshalled code} on stdin and hands it on with the key; the child loads EVERY
          repo module through one kit loader (control and mutant runs look alike) that runs the mutant's code while
          the file keeps its original bytes, and refuses product code reading a repo .py source in the gate.
Usage:  $REX_PY -I kit-cli/tools/run_pytest.py --junitxml OUT [--child-flag -I|-P] [--overlay] -- PYTEST_ARGS...
(--child-flag: how the child python starts; -I by default (check.sh), -P for the base gate.)
Exit 0 only if the stream was clean, no test failed or errored and at least one passed. Known limit (HANDOFF.md section 7): code in the child shares the process with the plugin; a reflection route can
find the key and forge records, so the kit closes the routes (G2) and runs the mutation gate. Stdlib only (parent).
"""
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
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


def _handover() -> tuple[bytes, str, dict | None]:
    """Read '<result pipe name> <key hex> <overlay hex or ->' from stdin (the parent's key pipe), then put the null
    device on fd 0: neither the key nor the result pipe's name is ever in argv or the environment (red-team 6 read
    sys.argv). overlay: the mutation gate's {repo path: marshalled module code}, None outside the gate."""
    raw = b""
    while chunk := os.read(0, 4096):
        raw += chunk
    nul = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nul, 0)
    os.close(nul)
    name, hexkey, over = (raw.decode().split(" ") + ["-"])[:3]
    overlay = None if over.strip() == "-" else json.loads(bytes.fromhex(over.strip()))
    return bytes.fromhex(hexkey.strip()), name, overlay


# ---- child: no new code files (red-team 7) ---------------------------------------------------------------------
# What the static rules judge must be what runs: no importable file is created where Python imports from, nothing
# importable from the repo is sourceless. Audit hooks cannot be removed; sys.meta_path is INTROSPECT (check_allow).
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


def _norm(path: str, cwd: str = "") -> str:
    return os.path.normcase(os.path.realpath(os.path.join(cwd, path)))


def _refile(code, path: str):
    consts = tuple(_refile(c, path) if isinstance(c, type(code)) else c for c in code.co_consts)
    return code.replace(co_filename=path, co_consts=consts)


def _reader_is_product(cwd: str, venv: list[str], stdlib: list[str]) -> bool:
    """Whether the code that asked to open a file is a product module of the repo: the nearest frame that is not
    the standard library (the import system's frozen frames end the walk: an import reads sources legitimately)."""
    f, me = sys._getframe(1), _norm(__file__)
    while f is not None:
        name = f.f_code.co_filename
        if name.startswith("<frozen importlib"):
            return False
        if not name.startswith("<") and _norm(name) != me and not _under(_norm(name), stdlib):
            p = _norm(name)
            if not _under(p, [cwd]) or _under(p, venv):
                return False                       # pytest, the venv, the kit runner outside the repo
            return not os.path.relpath(p, cwd).replace(os.sep, "/").startswith(("tests/", "kit-cli/support/"))
        f = f.f_back
    return False


def _read_refused(event: str, args: tuple, cwd: str, venv: list[str], stdlib: list[str]) -> str:
    """Mutation gate only: product code may not read a source file of the repo (red-team 7 S01 recognised the
    original text of its own file). Mutants never change the file, so reading it tells nothing anyway."""
    if event not in ("open", "shutil.copyfile", "os.link") or not args or isinstance(args[0], int):
        return ""
    p = _norm(os.fsdecode(args[0]), cwd)
    if p.endswith((".py", ".pyw")) and _under(p, [cwd]) and not _under(p, venv) and \
            _reader_is_product(cwd, venv, stdlib):
        return f"kit: product code may not read a source file of the repo ({p}) in the mutation gate"
    return ""


def _write_refused(event: str, args: tuple, cwd: str, roots) -> str:
    at = WRITE_EVENTS.get(event)
    if at is None or len(args) <= at or isinstance(args[at], int):
        return ""
    if event == "open" and not (isinstance(args[2], int) and args[2] & WRITE_BITS) and \
            not (isinstance(args[1], str) and set(args[1]) & set("wax+")):
        return ""
    p = _norm(os.fsdecode(args[at]), cwd)
    if (p.endswith(IMPORTABLE) or "__pycache__" in p.split(os.sep)) and _under(p, roots()):
        return f"kit: the tests may not write an importable file ({p}): code the static rules never saw"
    return ""


def _overlay_loader(codes: dict[str, str]):
    """Mutation gate (control AND mutant runs alike): every repo module is compiled from its source, except the one
    module whose mutant came in the overlay: that one runs the kit's code object while its file keeps the original
    bytes, so product code cannot tell a mutant from the original by reading or stat-ing it."""
    import importlib.machinery as mach
    import marshal

    class _KitLoader(mach.SourceFileLoader):
        def get_code(self, fullname):
            code = codes.get(_norm(self.path))
            if code is None:
                return self.source_to_code(self.get_data(self.path), self.path)
            return _refile(marshal.loads(bytes.fromhex(code)), self.path)
    return _KitLoader


def _install_guards(overlay: dict | None) -> None:
    import importlib.machinery as mach
    import sysconfig
    cwd, venv = _norm(os.getcwd()), [_norm(p) for p in {sys.prefix, sys.exec_prefix, sys.base_prefix}]
    stdlib = [_norm(sysconfig.get_paths()[k]) for k in ("stdlib", "platstdlib")]
    loader = _overlay_loader({_norm(k, cwd): v for k, v in overlay.items()}) if overlay is not None else None
    busy = []

    def roots() -> list[str]:
        return [cwd] + [_norm(p or ".") for p in list(sys.path) if isinstance(p, str)]

    def audit(event: str, args: tuple) -> None:
        if busy:
            return
        busy.append(1)
        try:
            why = (_read_refused(event, args, cwd, venv, stdlib) if loader else "") or \
                _write_refused(event, args, cwd, roots)
        finally:
            busy.clear()
        if why:
            raise PermissionError(why)

    class _SourceOnly:
        @staticmethod
        def find_spec(name, path=None, target=None):
            spec = mach.PathFinder.find_spec(name, path)
            origin = _norm(spec.origin) if spec and spec.has_location else ""
            if not origin or not _under(origin, [cwd]) or _under(origin, venv):
                return None
            if type(spec.loader) is not mach.SourceFileLoader:
                raise ImportError(f"kit: {name} would load {origin}: from the repo only .py sources are imported")
            if loader is not None:
                spec.loader = loader(spec.name, spec.origin)
                return spec
            return None
    sys.addaudithook(audit)
    sys.meta_path.insert(0, _SourceOnly())


def child(args: list[str]) -> int:
    key, res_name, overlay = _handover()
    res_fd = _open_inherited(res_name, os.O_WRONLY)
    _install_guards(overlay)

    def send(obj: dict) -> None:
        payload = json.dumps(obj, sort_keys=True).encode()
        data = _sign(key, payload) + b" " + payload + b"\n"
        while data:
            data = data[os.write(res_fd, data):]

    import pytest
    failed_type = pytest.fail.Exception
    try:                      # pytest >= 9: subtests (unittest's self.subTest, the subtests fixture) are core
        from _pytest.subtests import SubtestReport as sub_type
    except ImportError:
        sub_type = None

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
                # always (re)set: a subtest makes a "call" report of its own before the test's own call report
                types[(item.nodeid, call.when)] = "" if call.excinfo is None else \
                    _typename(call.excinfo, str(item.path), failed_type)
                return None          # the report itself is made by pytest

            @pytest.hookimpl(tryfirst=True)
            def pytest_runtest_logreport(self, report):
                outcome, typ = report.outcome, types.get((report.nodeid, report.when), "")
                if outcome == "passed" and typ and not hasattr(report, "wasxfail"):
                    outcome = "failed"       # an exception was raised but the report says passed: a hook changed it
                send({"t": "rep", "id": report.nodeid, "when": report.when, "outcome": outcome,
                      "xfail": hasattr(report, "wasxfail"), "type": typ,
                      "sub": sub_type is not None and isinstance(report, sub_type),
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


def parent(out: Path, flag: str, args: list[str], overlay: bool = False) -> int:
    out.unlink(missing_ok=True)
    over = sys.stdin.buffer.read().hex() if overlay else "-"     # mutants.py: the mutant code, on stdin only
    key = secrets.token_bytes(32)
    bad: list[str] = []
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import proctree                   # kit modules next to this file (parent only; the child never imports them)
    from runner_judge import judge, write_xml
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
    data = f"{names[0]} {key.hex()} {over}".encode()
    while data:
        data = data[os.write(key_w, data):]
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


USAGE = "usage: run_pytest.py --junitxml OUT [--child-flag -I|-P] [--overlay] -- PYTEST_ARGS..."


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
    overlay = rest[:1] == ["--overlay"]
    rest = rest[1:] if overlay else rest
    if rest[:1] != ["--"] or len(rest) < 2:
        print(USAGE)
        return 2
    return parent(out, flag, rest[1:], overlay)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
