<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: opencode/iceman-free
Licensed under MIT License
-->

# K1c Mint run 2 (2026-12-12)

Branch: `rex-cli`. No product code changed, no fixes.

## 1. Environment / commit

```
$ git log --oneline -1
6255b42 docs: next Mint run - verify the K1c runner fixes

$ python3 --version
Python 3.12.3

$ .venv-test/bin/python -m pytest --version
pytest 9.0.2
```

## 2. Selftests

Env for runs: `export REX_PY="$PWD/.venv-test/bin/python"`

### `selftest_cheats.py`
- Last line: `SELFTEST-CHEATS: OK (189 checks)`
- FAIL lines: none

### `selftest_toy.py`
- Last line: `SELFTEST-TOY: OK (16 checks)`
- FAIL lines: none

### `selftest_kit.py`
- Last line: `SELFTEST: OK (145 checks)`
- FAIL lines: none

## 3. Base gate (`bash kit-cli/tools/base-gate.sh`)

- `BASE: passed=` line: `BASE: passed=4599`
- Last line: `BASE: GREEN`
- `grep -E '^(RED:|ERROR: runner:|RUN_PYTEST:|JUNIT:)'` output:

```
RUN_PYTEST: tests=4599 passed=4599 failed-or-error=0 other=0 code=0 sha256=93b2a3dd402cbd54bc2e10b9ca722dc84db9aa73b015e0c8470637f9b937f85d
JUNIT: tests=4599, passed=4599, failed=0, errors=0, skipped=0
```

## 4. Unexpected results

None. All expected results matched (selftests OK with no FAIL lines; base gate GREEN, passed=4599, no `ERROR: runner:` / no RED lines).
