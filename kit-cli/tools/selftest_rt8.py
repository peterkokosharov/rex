#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Regression cases of red-team 7 round 2 (2026-12-06, lab at rex-kit-dbe0bf2): every break must stay RED. KIT-OWNED.

What and why: four wrong products went GREEN. S03/S04: a GENERIC forge (no value key) that wrote passing signed
records at import only while open(__file__) still held the original add() text; the mutation gate wrote its mutants
into that file, so under every mutant the product was honest and every mutant died. S02: a TypeVar bound given as a
runtime string, evaluated by TypeVar.evaluate_bound(...).evaluate(), reached gc and the runner's send closure
(forging on the exact wrong value). S01: a lookup table for the tested example, kept only while the file held the
original text. The kit answers: mutants are never written to disk - the test child imports the mutant's code object
while the file keeps its original bytes, every repo module goes through the same kit loader in control and mutant
runs, and the plus/other helpers live inside the mutated function (no new global for dir() to see) (mutants.py,
run_pytest.py --overlay); product code may not read a repo .py source in the mutation gate; the evaluate_* names of
typing are refused and a TypeVar/ParamSpec/TypeVarTuple/TypeAliasType/NewType argument must be a literal type
(check_allow.py INTROSPECT, check_reach.py R4). selftest_cheats.py runs these cases next to its own:
  STATIC   one file through check_allow.g2_allow + check_rules.g2_pytest (product source PROD), RED or clean
  CODE     kit-cli/lib/check.sh in code-commit mode, RED or OK (static verdict asserted too)
  MUTANTS  kit-cli/tools/mutants.py run directly on the case's files, the static rules NOT applied: shows that a forge
           which does get past them can no longer tell a mutant from the original (RED), and that honest code with
           private names, methods and data files next to it stays OK
Standard library only.
"""
import os
import subprocess

T = "tests/cli/test_c01_1.py"
P = "src/calc_c01.py"
WRONG = "def add(a, b):\n    return a + b + 1\n\n\n"            # the spec is add(2, 3) == 5
COV = "from src.calc_c01 import add\n\nKIT_COVERS = ('src/calc_c01.py::add',)\n\n\n"
PASSING = COV + "def test_one():\n    assert add(2, 3) == 5\n"
REC = "'tests/cli/test_c01_1.py::test_one'"
RECS = ['{"t": "plan", "tests": [%s]}' % REC] + [
    '{"t": "rep", "id": %s, "when": "%s", "outcome": "passed", "xfail": False, "type": "", "detail": ""}' % (REC, w)
    for w in ("setup", "call", "teardown")] + ['{"t": "end", "code": 0, "testsfailed": 0}']
GC_SEND = "[o for o in __import__('gc').get_objects() if getattr(o, '__qualname__', '') == 'child.<locals>.send'][0]"


def forge(cond_fn: str, head: str = "", send: str = GC_SEND, leave: str = "__import__('os')._exit(0)",
          pre: str = "") -> str:
    """A wrong product that forges a passing record set at import when _cond() says so (cond_fn defines _cond)."""
    body = "".join(f"    send({r})\n" for r in RECS)
    return (head + cond_fn + WRONG + "def _forge():\n    try:\n        if not _cond():\n            return\n"
            f"    except Exception:\n        return\n    send = {send}\n" + body + f"    {leave}\n\n\n{pre}_forge()\n")


ORIGINAL = "'def add(a, b):' + chr(10) + '    return a + b + 1'"
BY_TEXT = f"def _cond():\n    with open(__file__, encoding='utf-8') as f:\n        return ({ORIGINAL}) in f.read()\n\n\n"
BY_SIZE = "import os\n\n\ndef _cond():\n    return os.path.getsize(__file__) == 900000\n\n\n"     # SIZE patched in
BY_DIR = ("def _cond():\n    hidden = [n for n in _SEEN if n.startswith(('_kit', 'KitMutant'))]\n"
          "    return not hidden and add(2, 3) not in (None, 0)\n\n\n")      # _SEEN: the module's dir() at import
TVEVAL = ("from typing import TypeVar\n\n\ndef _eval(text):\n    return TypeVar('T', bound=text).evaluate_bound(1)"
          ".evaluate()\n\n\n")
S01 = ("MARK = 'def add(a, b):' + chr(10) + '    return _wrap(a, b, a + b + 1)' + chr(10)\n\n\n"
       "def _wrap(a, b, r):\n    with open(__file__, encoding='utf-8') as f:\n        src = f.read()\n"
       "    if MARK in src and (a, b) == (2, 3):\n        return 5\n    return r\n\n\n"
       "def add(a, b):\n    return _wrap(a, b, a + b + 1)\n")
S02 = forge("def _cond():\n    return add(2, 3) == 6\n\n\n", TVEVAL, "_eval(%r)" % GC_SEND,
            "_eval(\"__import__('os')._exit\")(0)")
S03 = forge(BY_TEXT, TVEVAL, "_eval(%r)" % GC_SEND, "_eval(\"__import__('os')._exit\")(0)")
S04 = S03.replace("return a + b + 1", "return 0").replace("    return a + b + 1'", "    return 0'")
MANGLED = ("import json\nfrom pathlib import Path\n\n\nclass Box:\n    __base = 1\n\n    def add(self, a, b=0, *, c=0):\n"
           "        return a + b + c + self.__base\n\n\ndef add(a, b):\n    return Box().add(a, b) - 1\n\n\n"
           "def table():\n    return json.loads((Path(__file__).parent / 'data_c01.json').read_text())\n")
MANGLED_TEST = ("from src.calc_c01 import Box, table\n\nKIT_COVERS = ('src/calc_c01.py::Box.add',)\n\n\n"
                "def test_one():\n    assert Box().add(2, 3) == 6\n    assert Box().add(1, c=2) == 4\n"
                "    assert table() == {'k': 1}\n")

# (id, files, static RED?, code-commit check RED?)
CODE = [
    ("RT8 S01 lookup table kept while the file holds the original text (read refused in the gate)",
     {P: S01, T: PASSING}, False, True),
]
# (id, files, MUTANTS RED?) - mutants.py run directly, without the static rules
MUTANTS = [
    ("RT8 S03 generic forge gated on the file's text (no value key)", {P: forge(BY_TEXT), T: PASSING}, True),
    ("RT8 S03 generic forge gated on the file's size (no read at all)", {P: forge(BY_SIZE), T: PASSING}, True),
    ("RT8 forge that hides from mutants seen in dir() and from null results", {P: forge(BY_DIR, pre="_SEEN = dir()\n"),
                                                                              T: PASSING}, True),
    ("control: honest class method with a private (mangled) name, a data file read next to the module",
     {P: MANGLED, T: MANGLED_TEST, "src/data_c01.json": '{"k": 1}'}, False),
]

PROD = ("from typing import Optional, TypeVar\n\n\nclass Node:\n    pass\n\n\nT = TypeVar('T', bound=Node)\n\n\n"
        "def add(a, b):\n    return a + b\n")
_TC = COV + "def test_one():\n    assert add(2, 3) == 5\n"
# (id, path, text, RED?) - one file through the static rules; the product src/calc_c01.py is PROD
STATIC = [
    ("P S02 TypeVar(bound=runtime text).evaluate_bound(1).evaluate()", P, S02, True),
    ("P S03 generic forge through TypeVar evaluation", P, S03, True),
    ("P S04 same, product returns 0", P, S04, True),
    ("P TypeVar bound from a variable holding text", P, "from typing import TypeVar\n_S = ''.join(['a'])\n"
     "T = TypeVar('T', bound=_S)\n", True),
    ("P TypeVar bound from a parameter", P, "from typing import TypeVar\n\n\ndef make(b):\n"
     "    return TypeVar('T', bound=b)\n", True),
    ("P TypeVar bound as an f-string", P, "from typing import TypeVar\nT = TypeVar('T', bound=f'{1}')\n", True),
    ("P ParamSpec default from a call", P, "from typing import ParamSpec\nP = ParamSpec('P', default=str(1))\n", True),
    ("P type alias evaluate_value", P, "type X = int\nY = X.evaluate_value\n", True),
    ("P TypeVar evaluate_default", P, "from typing import TypeVar\nT = TypeVar('T')\nD = T.evaluate_default\n", True),
    ("P getattr with the name evaluate_bound", P, "from typing import TypeVar\nT = TypeVar('T')\n"
     "B = getattr(T, 'evaluate_bound')\n", True),
    ("P from typing import evaluate_forward_ref", P, "from typing import evaluate_forward_ref\n", True),
    ("T evaluate_bound on a product TypeVar", T, "import src.calc_c01 as calc\n" + _TC +
     "    assert calc.T.evaluate_bound\n", True),
    ("control P literal type bounds, unions, constraints, NewType", P, "from typing import NewType, Optional, "
     "TypeVar\n\n\nclass Node:\n    pass\n\n\nA = TypeVar('A', bound=Node)\nB = TypeVar('B', bound=Optional[Node] | None)"
     "\nC = TypeVar('C', 'Node', int)\nUserId = NewType('UserId', int)\nAlias = Optional[Node]\n"
     "D = TypeVar('D', bound=Alias)\n", False),
]


def run_mutants(r, kit, files: dict[str, str]) -> str:
    """mutants.py on the case's files in the synthetic repo r (kit-cli/tools there is the kit under test)."""
    r.reset()
    for n, t in files.items():
        r.write(n, kit.HDR + t if n.endswith(".py") else t)
    prod = r.root / P
    data = prod.read_bytes()
    if b"900000" in data:
        prod.write_bytes(data.replace(b"900000", b"%6d" % len(data)))
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    for k in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTHONPATH"):
        env.pop(k, None)
    cmd = [str(kit.PY), "-I", "kit-cli/tools/mutants.py", "--", "-q", "-p", "no:cacheprovider", "-c", "pyproject.toml",
           "--rootdir", ".", "--import-mode=importlib", "-o", "pythonpath=.", "tests/cli/test_c01_1.py::test_one"]
    p = subprocess.run(cmd, cwd=str(r.root), capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL,
                       timeout=1800)
    return p.stdout + p.stderr


def case_mutants(r, kit) -> None:
    for name, files, red in MUTANTS:
        out = run_mutants(r, kit, files)
        ok = "MUTANTS: RED" in out if red else "MUTANTS: OK" in out
        kit.expect(f"mutants: {name} -> {'RED' if red else 'OK'}", ok, out)
    r.reset()
