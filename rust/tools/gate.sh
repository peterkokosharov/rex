#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# The gate for one rexlib step (rust/STEPS.md). KIT-OWNED; the implementer never edits it. Adapted from the kiko
# lib kit's lib-kit/tools/gate.sh.
# Usage (from anywhere, on branch rust-lib only):  bash rust/tools/gate.sh R01          one step
#                                                 bash rust/tools/gate.sh R08 --all    plus every earlier gate
# Runs: 0 branch is rust-lib, 1 kit unchanged + commit rules (check_kit.py), 2 the rex base gate
# (rust/tools/base-gate.sh: pinned kiko kernel, pre-existing rexlib tests, the rex-fs crate if it exists),
# 3 rules (check_rules.py), 4 the step gate: the "(kit)" ids of the step are run here, every other id [RNN.k] of
# STEPS.md needs a line "check RNN.k -- ..." in rust/gates/rNN.sh and the line "OK: RNN.k" that rust/lib/check.sh
# prints, 5 no skip/xfail/ignored marker in any test output (N18; the base run of the pre-existing tests may have
# at most budgets.toml [base] pytest_skipped_max plain skips), 6 SKIPPED lines only from the step's allow-list in
# budgets.toml [skips] (N15). A SKIP is never a pass.
# The evidence the reviewer trusts is the CI run of .github/workflows/rex-kernel-gates.yml, not rust/run/ logs.
# Full log: rust/run/gate-RNN.log. Last line: "GATE: GREEN" or "GATE: RED".
set -uo pipefail
step="${1:?usage: gate.sh RNN [--all]}"; all="${2:-}"
[[ "$step" =~ ^R[0-9][0-9]$ ]] || { echo "usage: gate.sh RNN [--all]"; exit 2; }
n=$((10#${step#R}))
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
mkdir -p rust/run
LOG="rust/run/gate-$step.log"; : > "$LOG"
rc=0
red() { echo "RED: $*" | tee -a "$LOG"; rc=1; }
section() { echo "== $*" | tee -a "$LOG"; }

section "0 branch"
branch="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo '?')"
if [ "$branch" != "rust-lib" ]; then
  red "gate runs only on branch rust-lib (current: $branch)"
  echo "GATE: RED" | tee -a "$LOG"; exit 1
fi

section "1 kit files unchanged, commit rules"
python3 -I rust/tools/check_kit.py > rust/run/kit.out 2>&1 || red "kit changed or commit rules broken (rust/run/kit.out)"
cat rust/run/kit.out >> "$LOG"; grep -E '^RED' rust/run/kit.out | head -n 20; tail -n 1 rust/run/kit.out

section "2 rex base gate (rust/tools/base-gate.sh)"
bash rust/tools/base-gate.sh > rust/run/base.out 2>&1 || red "base gate: see rust/run/base.out (grep RED:)"
cat rust/run/base.out >> "$LOG"; grep -E '^RED:' rust/run/base.out | head -n 20 || true
[ -f rust/run/kernel.env ] && { set -a; . rust/run/kernel.env; set +a; }

section "3 rules"
python3 -I rust/tools/check_rules.py --step "$step" > rust/run/rules.out 2>&1 || red "rules (grep '^RED' rust/run/rules.out)"
cat rust/run/rules.out >> "$LOG"; grep -E '^RED' rust/run/rules.out | head -n 20

# kit_ids RNN: the check ids of RNN that STEPS.md marks "(kit)".
kit_ids() { sed -n "/^## $1 /,/^## R[0-9]/p" rust/STEPS.md | grep -oE "^- \[$1\.[0-9]+\] \(kit\)" | grep -oE "$1\.[0-9]+"; }

# kit_check ID: the checks gate.sh runs itself (STEPS.md "(kit)"); prints "OK: ID" only when they pass.
kit_check() {
  local id="$1" ok=1
  case "$id" in
    R05.5) python3 -I rust/tools/check_rules.py --step R05 > /dev/null || ok=0 ;;
    R08.4)
      local paths=() p
      # only what this plan writes: rust/tools-lib/ and the implementer's rex-kernel.yml (rex's own publish
      # workflows for rexlib/lib-rex exist since before this plan, are the owner's and are kit files here)
      for p in rust/tools-lib .github/workflows/rex-kernel.yml; do
        [ -e "$p" ] && paths+=("$p")
      done
      if [ "${#paths[@]}" -gt 0 ] && grep -rniE 'twine|pypi-publish|PYPI|repository-url' "${paths[@]}"; then ok=0; fi ;;
    R08.5) python3 -I rust/tools/check_ci.py .github/workflows/rex-kernel.yml || ok=0 ;;
    *) echo "gate.sh has no kit check for $id"; ok=0 ;;
  esac
  [ "$ok" = 1 ] && echo "OK: $id"
  return 0
}

# step_gate RNN: kit checks + rust/gates/rNN.sh; every id of STEPS.md needs its OK line.
step_gate() {
  local s="$1" g out want kits id
  g="rust/gates/r${s#R}.sh"; out="rust/run/r${s#R}.out"
  [ -f "$g" ] || { red "$g missing"; return; }
  kits=$(kit_ids "$s" | tr '\n' ' ')
  { for id in $kits; do kit_check "$id"; done; } > "$out" 2>&1
  bash "$g" >> "$out" 2>&1 || red "$g failed (see $out)"
  cat "$out" >> "$LOG"
  grep -q 'NOT IMPLEMENTED' "$out" && red "$g is not implemented yet"
  want=$(sed -n "/^## $s /,/^## R[0-9]/p" rust/STEPS.md | grep -oE "\[$s\.[0-9]+\]" | tr -d '[]' | sort -u)
  [ -n "$want" ] || red "no check ids for $s in rust/STEPS.md"
  for id in $want; do
    grep -qx "OK: $id" "$out" || red "$s: no 'OK: $id'"
    case " $kits " in *" $id "*) continue ;; esac
    grep -qE "^[[:space:]]*check[[:space:]]+${id//./\\.}[[:space:]]+--[[:space:]]" "$g" \
      || red "$g has no line 'check $id -- <command>'"
  done
  python3 -I rust/tools/check_rules.py --out-markers "$out" | tee -a "$LOG" | grep -q . && red "skip markers in $out"
  check_skips "$s" "$out"
}

# check_skips RNN FILE: every "SKIPPED: x" in FILE must be allowed for RNN in budgets.toml [skips].
check_skips() {
  local s="$1" f="$2" allowed line
  allowed=$(python3 -I -c "import tomllib,sys;print('\n'.join(tomllib.load(open('rust/budgets.toml','rb'))['skips'].get(sys.argv[1],[])))" "$s")
  while IFS= read -r line; do
    grep -qxF "${line#*SKIPPED: }" <<< "$allowed" || red "not allowed for $s: $line"
  done < <(grep -oE 'SKIPPED: .*' "$f" || true)
}

section "4 step gate rust/gates/r${step#R}.sh"
step_gate "$step"

section "5 skip markers in the base gate output (N18)"
base_skips=$(python3 -I -c "import tomllib;print(tomllib.load(open('rust/budgets.toml','rb'))['base']['pytest_skipped_max'])")
python3 -I rust/tools/check_rules.py --out-markers rust/run/base.out --allow-skipped "$base_skips" | tee -a "$LOG" \
  | grep -q . && red "skip/xfail/ignored markers in rust/run/base.out"
check_skips "$step" rust/run/base.out

if [ "$all" = "--all" ]; then
  section "6 replay of earlier step gates"
  for i in $(seq 1 $((n - 1))); do step_gate "$(printf 'R%02d' "$i")"; done
fi

if [ "$rc" = 0 ]; then echo "GATE: GREEN" | tee -a "$LOG"; else echo "GATE: RED" | tee -a "$LOG"; fi
exit "$rc"
