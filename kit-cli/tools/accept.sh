#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: openai/gpt-5-4
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
STEP="${1:-}"
[ -n "$STEP" ] || { echo "usage: $0 C01"; exit 2; }
[[ "$STEP" =~ ^C[0-9][0-9]$ ]] || { echo "bad step: $STEP"; exit 2; }
branch="$(git rev-parse --abbrev-ref HEAD)"
if [ "$branch" != "rex-cli" ]; then
  # allow proof accept only on proof branches for proof steps
  proof_steps=$(python3 -I -c "import tomllib; c=tomllib.load(open('kit-cli/kit.toml','rb')); print(' '.join(c.get('proof',{}).get('steps',[])))" 2>/dev/null || true)
  proof_branches=$(python3 -I -c "import tomllib; c=tomllib.load(open('kit-cli/kit.toml','rb')); print(' '.join(c.get('proof',{}).get('branches',[])))" 2>/dev/null || true)
  case " $proof_steps " in *" $STEP "*) ;; *) echo "accept.sh: only on rex-cli (current: $branch)"; exit 1 ;; esac
  case " $proof_branches " in *" $branch "*) ;; *) echo "accept.sh: proof step $STEP not allowed on $branch"; exit 1 ;; esac
else
  proof_steps=$(python3 -I -c "import tomllib; c=tomllib.load(open('kit-cli/kit.toml','rb')); print(' '.join(c.get('proof',{}).get('steps',[])))" 2>/dev/null || true)
  case " $proof_steps " in *" $STEP "*) echo "accept.sh: proof step $STEP not allowed on rex-cli"; exit 1 ;; esac
fi
# gate must be green
bash kit-cli/tools/gate.sh "$STEP" --all
git add -A
git commit -m "KIT: $STEP accept" -m "AI-Models: openai/gpt-5-4"
echo "ACCEPTED $STEP"
