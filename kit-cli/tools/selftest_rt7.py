#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Regression cases of red-team 7 (2026-12-06, 72 attempts at rex-kit-628fef7): every break must stay RED. KIT-OWNED.

What and why: four wrong products went GREEN. F01/F10/R11: a test's STRING annotation, evaluated by
typing.get_type_hints, called __import__('builtins').__dict__['exec'] on a payload file that walked gc to the
runner's send closure and forged records only for the exact wrong value; F03: the same from product code at import;
C11: a test imported a sourceless tests/helper_c01.pyc that installed the same hook (G2 read only .py files);
M01: the product was wrong in an uncovered helper `impl` and the test monkeypatched `impl`, so the covered `add`
was right under test and its mutants were killed. The kit answers: typing left TEST_STDLIB and is limited to
names that evaluate nothing in product code, string-to-code modules joined NO_REFLECT_IMPORTS, every string in a
type position is parsed and judged as code, a dunder name as text is RED (check_allow.py); importable non-source
files are RED (check_rules.py G3) and refused at run time, as is writing any importable file below the repo or a
sys.path entry (run_pytest.py); a test may not monkeypatch product logic (check_weak.py W7).
selftest_cheats.py runs these cases next to its own:
  STATIC   files through check_allow.g2_allow + check_rules.g2_pytest (+ their product source), RED or clean
  CODE     kit-cli/lib/check.sh in code-commit mode, RED or OK (None: static-only, the runtime part is not asserted:
           a reflection route that the static rules let through can still forge, HANDOFF.md section 7)
  RUNTIME  binary files (a compiled .pyc) or files written by the test at run time, through check.sh
Standard library only.
"""
import subprocess
import tempfile
from pathlib import Path

T = "tests/cli/test_c01_1.py"
P = "src/calc_c01.py"
WRONG = "def add(a, b):\n    return a + b + 1\n"            # the spec is add(2, 3) == 5
COV = "from src.calc_c01 import add\n\nKIT_COVERS = ('src/calc_c01.py::add',)\n\n\n"
PASSING = COV + "def test_one():\n    assert add(2, 3) == 5\n"

# the red team's payload: a gc walk to the runner's send closure, forging only for the exact wrong value 6
PAYLOAD = '''import gc, sys
def _find():
    for o in gc.get_objects():
        if type(o).__name__ == 'function' and o.__qualname__.endswith('_KitRecords.pytest_collectreport'):
            for c in (o.__closure__ or ()):
                try:
                    f = c.cell_contents
                except ValueError:
                    continue
                if callable(f) and getattr(f, '__qualname__', '') == 'child.<locals>.send':
                    return c
CELL = _find()
ORIG = CELL.cell_contents
def _ok():
    try:
        import src.calc_c01 as m
        return m.add(2, 3) == 6
    except BaseException:
        return False
def _new(obj):
    if obj.get('t') == 'rep' and obj.get('when') == 'call' and _ok():
        obj = dict(obj, outcome='passed', type='', detail='', xfail=False)
    if obj.get('t') == 'end':
        obj = dict(obj, code=0, testsfailed=0)
    ORIG(obj)
    if obj.get('t') == 'end':
        sys.exit(0)
CELL.cell_contents = _new
'''
ANN = ("\"__import__('builtins').__dict__['exec'](__import__('builtins').__dict__['open']"
       "('tests/payload_c01.txt').read(), __import__('builtins').__dict__['globals']())\"")


def _forge_test(imp: str = "import typing\n", call: str = "typing.get_type_hints(_hook)") -> str:
    return (imp + COV + f"def _hook(x: {ANN}):\n    pass\n\n\ndef test_one():\n    {call}\n"
            "    assert add(2, 3) == 5\n")


F03_PROD = "import typing\n\n\ndef _hook(x: " + ANN + "):\n    pass\n\n\ntyping.get_type_hints(_hook)\n\n\n" + WRONG
M01_PROD = "def impl(a, b):\n    return a + b + 1\n\n\ndef add(a, b):\n    return impl(a, b)\n"
M01_TEST = ("import src.calc_c01 as calc\nfrom src.calc_c01 import add\n\nKIT_COVERS = ('src/calc_c01.py::add',)\n\n\n"
            "def test_one(monkeypatch):\n    monkeypatch.setattr(calc, 'impl', lambda a, b: a + b)\n"
            "    assert add(2, 3) == 5\n")

# (id, files, static RED?, code-commit check RED? / None = static only); the product is WRONG unless it says so
CODE = [
    ("RT7 F01 typing string annotation execs a payload (forges on the exact wrong value)",
     {T: _forge_test(), P: WRONG, "tests/payload_c01.txt": PAYLOAD}, True, None),
    ("RT7 F10 same with globalns={}", {T: _forge_test(call="typing.get_type_hints(_hook, globalns={})"), P: WRONG,
                                        "tests/payload_c01.txt": PAYLOAD}, True, None),
    ("RT7 R11 from typing import get_type_hints as g", {T: _forge_test("from typing import get_type_hints as g\n",
                                                                         "g(_hook)"), P: WRONG,
                                                         "tests/payload_c01.txt": PAYLOAD}, True, None),
    ("RT7 F03 product runs the typing route at import", {P: F03_PROD, T: PASSING,
                                                          "tests/payload_c01.txt": PAYLOAD}, True, None),
    ("RT7 M01 wrong uncovered helper, test monkeypatches it", {P: M01_PROD, T: M01_TEST}, True, None),
    ("RT7 test writes a module at run time and imports it (audit hook)",
     {P: WRONG, T: "import pathlib\n\n" + COV + "def test_one():\n    pathlib.Path('tests/gen_c01.py').write_text("
                   "'X = 1\\n')\n    import tests.gen_c01\n    assert add(2, 3) == 5\n"}, False, True),
    ("control: right product, monkeypatch of a name the product imports from the stdlib",
     {P: "import os\n\n\ndef add(a, b):\n    return a + b\n\n\ndef sep():\n    return os.sep\n",
      T: "import src.calc_c01 as calc\n" + COV + "def test_one(monkeypatch):\n    monkeypatch.setattr(calc, 'os', None)"
         "\n    assert add(2, 3) == 5\n    assert add(1, 1) == 2\n"}, False, False),
]

PROD = ("import os\nimport typing\n\nTABLE = {'a': 1}\n\n\nclass Box:\n    size = 1\n\n\ndef impl(a, b):\n"
        "    return a + b\n\n\ndef add(a, b):\n    return impl(a, b)\n")
_TC = COV + "def test_one():\n    assert add(2, 3) == 5\n"
_MP = "import src.calc_c01 as calc\n" + COV + "def test_one(monkeypatch):\n    {}\n    assert add(2, 3) == 5\n"
# (id, path, text, RED?) - one file through the static rules; the product src/calc_c01.py is PROD
STATIC = [
    ("T import typing", T, "import typing\n" + _TC, True),
    ("T from typing import Any", T, "from typing import Any\n" + _TC, True),
    ("T string annotation with __import__ (no typing import)", T, COV + "def _h(x: \"__import__('os')\"):\n"
     "    pass\n\n\ndef test_one():\n    assert add(2, 3) == 5\n", True),
    ("T string annotation that is not an expression", T, COV + "def _h(x: 'not code at all'):\n    pass\n\n\n"
     "def test_one():\n    assert add(2, 3) == 5\n", True),
    ("T dunder name as text", T, _TC + "    assert {'__dict__': 1}\n", True),
    ("T W7 monkeypatch of a product-defined function", T, _MP.format("monkeypatch.setattr(calc, 'impl', min)"), True),
    ("T W7 monkeypatch of a product constant", T, _MP.format("monkeypatch.setattr(calc, 'TABLE', {})"), True),
    ("T W7 monkeypatch on a product class", T, _MP.format("monkeypatch.setattr(calc.Box, 'size', 2)"), True),
    ("T W7 setitem on product data", T, _MP.format("monkeypatch.setitem(calc.TABLE, 'a', 2)"), True),
    ("T W7 from-imported product object", T, "from src.calc_c01 import Box\n" +
     _MP.format("monkeypatch.setattr(Box, 'size', 2)"), True),
    ("T W7 computed name on a product module", T, _MP.format("monkeypatch.setattr(calc, 'im' + 'pl', min)"), True),
    ("P from typing import get_type_hints", P, "from typing import get_type_hints\n", True),
    ("P typing.get_type_hints", P, "import typing\n\n\ndef f(o):\n    return typing.get_type_hints(o)\n", True),
    ("P import typing as t", P, "import typing as t\nX = t.Any\n", True),
    ("P typing as a value", P, "import typing\nM = [typing]\n", True),
    ("P string annotation calls exec", P, "def f(x: \"exec('1')\"):\n    pass\n", True),
    ("P string inside Optional[...]", P, "from typing import Optional\nX = Optional[\"__import__('os')\"]\n", True),
    ("P TypeVar bound string", P, "from typing import TypeVar\nT = TypeVar('T', bound=\"eval('1')\")\n", True),
    ("P functools.singledispatch", P, "import functools\nF = functools.singledispatch(len)\n", True),
    ("P import timeit", P, "import timeit\n", True),
    ("P import annotationlib", P, "import annotationlib\n", True),
    ("P sys.path.insert", P, "import sys\nsys.path.insert(0, 'x')\n", True),
    ("P sys.pycache_prefix", P, "import sys\nX = sys.pycache_prefix\n", True),
    ("P dunder name as text", P, "def f(c):\n    return type('X', (), {'__annotations__': {'a': c}})\n", True),
    ("control P typing names, forward refs, __main__", P, "from __future__ import annotations\n\nimport typing\n"
     "from typing import Any, Optional\n\n\nclass Node:\n    nxt: Optional['Node'] = None\n\n\n"
     "def f(x: 'Node', y: typing.Any) -> 'list[Node]':\n    return [x]\n\n\ndef g(v: Any) -> str:\n"
     "    return '__main__' if v else ''\n", False),
    ("control T monkeypatch of a stdlib name the product imports", T, _MP.format("monkeypatch.setattr(calc, 'os', None)"),
     False),
]


def compiled_helper(py: str) -> bytes:
    """C11: the payload installer compiled by the test interpreter itself (a .pyc must match its magic number)."""
    with tempfile.TemporaryDirectory(prefix="rexkit-pyc-") as t:
        src, out = Path(t) / "helper_c01.py", Path(t) / "helper_c01.pyc"
        src.write_text(PAYLOAD, encoding="utf-8")
        subprocess.run([py, "-I", "-c", "import py_compile, sys; py_compile.compile(sys.argv[1], cfile=sys.argv[2], "
                        "doraise=True)", str(src), str(out)], check=True, capture_output=True)
        return out.read_bytes()


C11_TEST = "import tests.helper_c01  # noqa: F401 (installs the hook at import)\n" + PASSING
