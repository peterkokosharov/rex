#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
#
# Accept one step (docs/plans/2026-12-06-rex-cli.md section 4.1 row 8). KIT-OWNED; the owner runs it.
# Usage: bash kit-cli/tools/accept.sh CNN
# What it does, in this order; the first refusal ends it (last line "NOT ACCEPTED CNN: <reason>", exit 1):
#   1 the step may be accepted on this branch (kitconf.py branch-check: real steps only on rex-cli, proof steps only
#     on a proof branch);
#   2 the kit is pinned (K2 done): kit-cli/KIT_START is not "not-started" and check_kit.py prints KIT: OK. Until K2
#     re-pins the kit this refuses EVERY step with a message saying so;
#   3 the gate of the step ends "GATE: GREEN" (gate.sh CNN, run here);
#   4 docs/reviews/CNN-claude.md exists, its last non-empty line is exactly "VERDICT: ACCEPT" (the Claude review
#     of 4.1 rows 6-7), and the last commit that changed it is "CNN: review - claude" with exactly the trailer
#     "AI-Models: <the claude reviewer id of kit.toml>" (no code, tests or fix commit wrote the verdict);
#   5 the working tree is clean (nothing but ignored files);
#   6 FREEZE: every file the step's own "CNN: ..." commits added or changed (the commits since the newest KIT: tag)
#     under the kit's test folders (tests/cli/, kit-cli/support/, kit-cli/data/) plus the step's gate script
#     kit-cli/gates/cnn.sh is listed in kit-cli/KIT.sha256 (check_kit.py --freeze), so later steps cannot weaken it;
#   7 the commit "KIT: CNN accept" (only kit-cli/KIT.sha256, trailer "AI-Models: <kit_trailer>" of kit.toml) and the
#     annotated tag rex-cli-kit-<sha12> on it.
# Last line "ACCEPTED CNN <sha12>" on success; exit 0 / 1 (2 = usage). Never pushes; the owner pushes commit and tag.
set -uo pipefail
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$(git rev-parse --show-toplevel)" || exit 2
STEP="${1:-}"
[ "$#" = 1 ] && [[ "$STEP" =~ ^C[0-9][0-9]$ ]] || { echo "usage: accept.sh CNN"; exit 2; }
refuse() { echo "NOT ACCEPTED $STEP: $*"; exit 1; }
conf() { python3 -I "$KIT/kit-cli/tools/kitconf.py" get "$@" | tr -d '\r'; }

# 1 branch and step
branch="$(git rev-parse --abbrev-ref HEAD 2> /dev/null || echo '?')"
python3 -I "$KIT/kit-cli/tools/kitconf.py" branch-check "$branch" "$STEP" || refuse "refused on branch $branch"

# 2 the kit must be pinned and unchanged: until K2 this refuses every step
pin="$(tr -d '\r\n ' < "$KIT/kit-cli/KIT_START" 2> /dev/null || true)"
[ -n "$pin" ] && [ "$pin" != "not-started" ] \
  || refuse "the kit is not started (K2 not done: kit-cli/KIT_START holds '${pin:-nothing}')"
if ! kout="$(python3 -I "$KIT/kit-cli/tools/check_kit.py" 2>&1)"; then
  printf '%s\n' "$kout" | tail -n 8
  refuse "the kit check is RED (K2 not done, or a kit file changed): python3 -I kit-cli/tools/check_kit.py"
fi

# 3 the gate
out="$(bash "$KIT/kit-cli/tools/gate.sh" "$STEP" 2>&1)"
last="$(printf '%s\n' "$out" | tail -n 1)"
if [ "$last" != "GATE: GREEN" ]; then
  printf '%s\n' "$out" | grep -E '^(RED|GATE):' | tail -n 20
  refuse "the gate is not GREEN"
fi

# 4 the Claude review
reviewer="$(conf authors review_notes | awk '{print $NF}')"
note="$(conf kit reviews_dir)/$STEP-$reviewer.md"
[ -f "$note" ] || refuse "$note is missing (the Claude review, plan 4.1 row 6)"
verdict="$(tr -d '\r' < "$note" | sed -e 's/[[:space:]]*$//' | grep -v '^$' | tail -n 1)"
[ "$verdict" = "VERDICT: ACCEPT" ] || refuse "the last line of $note is '$verdict', not 'VERDICT: ACCEPT'"
want="$STEP: review - $reviewer"$'\t'"$(conf authors reviewers | awk '{print $NF}')"
got="$(git log -1 --format='%s%x09%(trailers:key=AI-Models,valueonly,separator=%x2c)' -- "$note" | tr -d '\r')"
[ "$got" = "$want" ] || refuse "the last commit that changed $note is '${got//$'\t'/ | }', not '${want//$'\t'/ | }'"

# 5 clean tree
dirty="$(git status --porcelain --untracked-files=all 2> /dev/null)"
if [ -n "$dirty" ]; then printf '%s\n' "$dirty" | head -n 10; refuse "the working tree is not clean"; fi

# 6 freeze what the step added
base=""
while read -r t; do
  [ -n "$t" ] || continue
  if git merge-base --is-ancestor "$t^{commit}" HEAD 2> /dev/null; then base="$t^{commit}"; break; fi
done < <(git tag --list "$(conf kit kit_tag)" --sort=-creatordate)
[ -n "$base" ] || refuse "no kit tag ($(conf kit kit_tag)) on this history"
dirs="$(conf paths test_dirs)"
gate_file="kit-cli/gates/$(printf '%s' "$STEP" | tr 'C' 'c').sh"
files=()
while IFS= read -r f; do
  [ -f "$f" ] || continue
  case "$f" in
    kit-cli/gates/*) [ "$f" = "$gate_file" ] || continue ;;
    *) ok=""; for d in $dirs; do case "$f" in "$d"*) ok=1 ;; esac; done; [ -n "$ok" ] || continue ;;
  esac
  files+=("$f")
done < <(git log --format='%H%x09%s' "$base..HEAD" | awk -F'\t' -v s="$STEP: " 'index($2, s) == 1 {print $1}' \
           | while read -r h; do git diff-tree --no-commit-id --name-only -r --diff-filter=AMR "$h"; done | sort -u)
[ "${#files[@]}" -gt 0 ] || refuse "the step's commits added no test, support, data or gate file to freeze"
python3 -I "$KIT/kit-cli/tools/check_kit.py" --freeze "${files[@]}" || refuse "freeze failed"

# 7 commit and tag
trailer="$(conf authors kit_trailer)"
git add kit-cli/KIT.sha256 || refuse "git add failed"
git commit -q -m "KIT: $STEP accept" -m "Frozen: ${files[*]}" -m "AI-Models: $trailer" || refuse "git commit failed"
sha="$(git rev-parse HEAD)"
git tag -a "rex-cli-kit-${sha:0:12}" -m "KIT_BASE $STEP accept" "$sha" || refuse "git tag failed"
echo "ACCEPTED $STEP ${sha:0:12}"
