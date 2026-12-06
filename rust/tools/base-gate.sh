#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# The base gate of the rex kit (section 2 of rust/tools/gate.sh). KIT-OWNED; the implementer never edits it.
# Plays the role of kiko's container/convict-gate for the rex side:
#   1 the pinned kiko kernel (rust/tools/kernel.sh): builds, loads, ABI 1, header sha256 = rust/KERNEL.pin
#   2 the pre-existing rexlib tests: every tests/test_rexlib_*.py except test_rexlib_installed.py (it needs an
#     installed wheel; R08 runs that case), with the dev venv ($REX_PY, default .venv-test/bin/python, see
#     TESTING.md section 2) and the pinned kernel on the path (rust/run/kernel.env). Run through the kit's runner
#     rust/tools/run_pytest.py --junitxml rust/run/base-junit.xml --child-flag -P (the pytest child: no cwd on
#     sys.path, so a pytest.py or sitecustomize.py in the tree is never imported at start; its plugin sends signed
#     per-test records to the parent, which writes the XML after the child exited) with -c pyproject.toml
#     --rootdir . -o "pythonpath=$REX_KERNEL_PY ." (the pinned wrapper first on sys.path) and no plugin autoload;
#     the verdict is the runner's exit code AND the XML (rust/tools/check_junit.py with the sha256 the runner
#     printed: no failure/error, skips at most [base] pytest_skipped_max). gate.sh counts the passes from the same
#     XML (check_rules.py --counts).
#   3 only if the rex-owned crate rust/native/ exists (R05, fs = GO): cargo fmt --check, clippy -D warnings,
#     cargo test, release build, crates only from rust/budgets.toml [native] allowed_crates, .so size within
#     [native] so_bytes, NEEDED libraries libc family only, exported rf_* symbols == functions of rust/include/rex_fs.h
# Runs in the tree under test (env REX_REPO, set by gate.sh; default: the checkout holding this file); kit inputs
# (budgets.toml, kernel.sh, check_junit.py) come from the kit copy holding this file. Linux only (readelf, nm).
# Last line "BASE: GREEN" or "BASE: RED".
set -uo pipefail
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ROOT="$(cd "${REX_REPO:-$KIT}" && pwd)"
cd "$ROOT"
rc=0
red() { echo "RED: $*"; rc=1; }
PY="${REX_PY:-$ROOT/.venv-test/bin/python}"
budget() { python3 -I -c 'import sys,tomllib;d=tomllib.load(open(sys.argv[1],"rb"))
for k in sys.argv[2:]: d=d[k]
print(" ".join(d) if isinstance(d,list) else d)' "$KIT/rust/budgets.toml" "$@"; }

echo "== 1 pinned kiko kernel"
REX_REPO="$ROOT" bash "$KIT/rust/tools/kernel.sh" || red "pinned kernel (rust/tools/kernel.sh)"
# rust/run/kernel.env is parsed, never sourced (gate.sh load_kernel_env has the same pattern): 3 known keys, plain
# path characters; anything else = RED and no value is used.
KPY=""
if [ -f rust/run/kernel.env ]; then
  if grep -qvE '^(KIKO_KERNEL_LIB|REX_KERNEL_PY|REX_KERNEL_COMMIT)=[A-Za-z0-9_./+:@-]+$' rust/run/kernel.env; then
    red "rust/run/kernel.env has a line that is not KEY=value (3 known keys, plain path characters)"
  else
    KPY="$(sed -n 's/^REX_KERNEL_PY=//p' rust/run/kernel.env | head -n 1)"
    KIKO_KERNEL_LIB="$(sed -n 's/^KIKO_KERNEL_LIB=//p' rust/run/kernel.env | head -n 1)"
    export KIKO_KERNEL_LIB REX_KERNEL_PY="$KPY"
  fi
fi

echo "== 2 pre-existing rexlib tests"
if [ -x "$PY" ]; then
  tests=()
  for f in tests/test_rexlib_*.py; do
    case "$f" in tests/test_rexlib_installed.py) ;; *) tests+=("$f") ;; esac
  done
  junit=rust/run/base-junit.xml
  mkdir -p rust/run; rm -f "$junit"; : > rust/run/base-junit.start
  env -u PYTEST_ADDOPTS -u PYTEST_PLUGINS PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONPATH="$KPY" \
      "$PY" -I "$KIT/rust/tools/run_pytest.py" --junitxml "$junit" --child-flag -P -- -q -p no:cacheprovider \
      -c pyproject.toml --rootdir . -o "pythonpath=${KPY:+$KPY }." "${tests[@]}" < /dev/null \
      > rust/run/base-pytest.out 2>&1
  brc=$?
  cat rust/run/base-pytest.out
  sha="$(sed -n 's/^RUN_PYTEST: .* sha256=\([0-9a-f]\{64\}\)$/\1/p' rust/run/base-pytest.out | tail -n 1)"
  [ "$brc" = 0 ] || red "pre-existing rexlib tests (kit runner exit $brc)"
  if [ -z "$sha" ]; then
    red "pre-existing rexlib tests (no RUN_PYTEST line from the kit runner)"
  elif ! python3 -I "$KIT/rust/tools/check_junit.py" "$junit" --min-passed 1 --newer rust/run/base-junit.start \
      --sha256 "$sha" --allow-skipped "$(budget base pytest_skipped_max)"; then
    red "pre-existing rexlib tests (JUnit XML)"
  fi
else
  red "dev venv python missing: $PY (TESTING.md section 2; or set REX_PY)"
fi

echo "== 3 rex-owned crate rust/native"
if [ -f rust/native/Cargo.toml ]; then
  (cd rust/native && cargo fmt --check) || red "cargo fmt"
  (cd rust/native && cargo clippy --all-targets --quiet -- -D warnings) || red "clippy"
  out="$(cd rust/native && cargo test 2>&1)" || red "cargo test"
  printf '%s\n' "$out" > rust/run/base-cargo.out
  python3 -I "$KIT/rust/tools/check_junit.py" --cargo rust/run/base-cargo.out || red "cargo test (result lines)"
  (cd rust/native && cargo build --release --quiet) || red "release build"
  allowed=" $(budget native allowed_crates) "
  for c in $(cd rust/native && cargo tree --depth 1 -e normal --prefix none 2> /dev/null | tail -n +2 | awk '{print $1}'); do
    case "$allowed" in *" $c "*) ;; *) red "crate $c is not in rust/budgets.toml [native] allowed_crates" ;; esac
  done
  LIB=rust/native/target/release/librex_fs.so
  if [ -f "$LIB" ]; then
    size=$(stat -c %s "$LIB"); max=$(budget native so_bytes red)
    echo "size $size bytes (red above $max)"
    [ "$size" -le "$max" ] || red "librex_fs.so too big: $size > $max"
    for n in $(readelf -d "$LIB" | sed -n 's/.*Shared library: \[\(.*\)\]/\1/p'); do
      [[ "$n" =~ ^(libc\.so\.6|libm\.so\.6|libgcc_s\.so\.1|libpthread\.so\.0|libdl\.so\.2|librt\.so\.1|ld-linux.*)$ ]] \
        || red "librex_fs.so links $n (only the libc family is allowed)"
    done
    hdr=rust/include/rex_fs.h
    if [ -f "$hdr" ]; then
      want=$(sed 's#/\*.*\*/##' "$hdr" | grep -oE '\brf_[a-z0-9_]+[[:space:]]*\(' | tr -d '( ' | sort -u)
      have=$(nm -D --defined-only "$LIB" | awk '$2=="T"{print $3}' | grep -E '^rf_' | sort -u)
      [ "$want" = "$have" ] || red "exported rf_* symbols differ from $hdr: $(diff <(echo "$want") <(echo "$have") | tr '\n' ' ')"
    else
      red "rust/native exists but the reviewer's header $hdr does not (R05 starts only after it)"
    fi
  else
    red "missing $LIB"
  fi
else
  echo "rust/native not present (fs search not built yet, or DROPPED by the R01 review)"
fi

if [ "$rc" = 0 ]; then echo "BASE: GREEN"; else echo "BASE: RED"; fi
exit "$rc"
