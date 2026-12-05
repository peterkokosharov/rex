#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# Build the pinned kiko kernel and write rust/run/kernel.env. KIT-OWNED; the implementer never edits it.
# What and why: the rexlib phase depends on the kiko kernel ONLY through its C ABI (include/kiko_kernel.h, ABI 1)
# and its ctypes wrapper kikokernel, at one accepted kiko commit named in rust/KERNEL.pin by the reviewer. Nothing
# from kiko is copied into rex and the implementer never commits to kiko; the kernel is built here, locally.
# Kiko checkout: $KIKO, default ../kiko-src next to the rex checkout (read-only use: if its HEAD is not the pinned
# commit or rust/ has local changes, a detached git worktree at the pin is made under rust/run/kiko-pin).
# Checks: pin is not PENDING; the commit exists in $KIKO; sha256 of rust/include/kiko_kernel.h at the pin (CRLF read
# as LF) = the pinned header_sha256; cargo build --release; kikokernel.load() of the built library works (ABI 1).
# Writes rust/run/kernel.env (KIKO_KERNEL_LIB, REX_KERNEL_PY, REX_KERNEL_COMMIT). Last line "KERNEL: OK ..." or
# "KERNEL: RED"; exit 0 / 1. Usage (from anywhere): bash rust/tools/kernel.sh
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
rm -f rust/run/kernel.env   # a stale (or committed) file never survives a failed run; readers parse it, never source
fail() { echo "RED: $*"; echo "KERNEL: RED"; exit 1; }
pin() { python3 -I -c 'import sys,tomllib;print(tomllib.load(open(sys.argv[1],"rb"))["kernel"][sys.argv[2]])' \
          rust/KERNEL.pin "$1"; }
commit="$(pin commit)" || fail "rust/KERNEL.pin unreadable"
want_h="$(pin header_sha256)" || fail "rust/KERNEL.pin unreadable"
[ "$commit" != PENDING ] || fail "rust/KERNEL.pin is PENDING: the reviewer pins an accepted kiko commit first"
[[ "$commit" =~ ^[0-9a-f]{40}$ ]] || fail "rust/KERNEL.pin commit is not a full sha: $commit"
KIKO="${KIKO:-$ROOT/../kiko-src}"
git -C "$KIKO" rev-parse --git-dir > /dev/null 2>&1 || fail "no kiko git checkout at $KIKO (set KIKO=...)"
git -C "$KIKO" cat-file -e "$commit^{commit}" 2> /dev/null \
  || fail "pinned commit $commit is not in $KIKO (the owner fetches kiko; you never fetch)"
mkdir -p rust/run
if [ "$(git -C "$KIKO" rev-parse HEAD)" = "$commit" ] && [ -z "$(git -C "$KIKO" status --porcelain -- rust)" ]; then
  SRC="$(cd "$KIKO" && pwd)"
else
  SRC="$ROOT/rust/run/kiko-pin"
  if [ -e "$SRC" ] && [ "$(git -C "$SRC" rev-parse HEAD 2> /dev/null)" != "$commit" ]; then
    git -C "$KIKO" worktree remove --force "$SRC" > /dev/null 2>&1 || rm -rf "$SRC"
    git -C "$KIKO" worktree prune
  fi
  [ -e "$SRC" ] || git -C "$KIKO" worktree add --detach "$SRC" "$commit" > /dev/null \
    || fail "git worktree add of $commit failed"
fi
have_h="$(python3 -I -c 'import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],"rb").read().replace(b"\r\n",b"\n")).hexdigest())' \
          "$SRC/rust/include/kiko_kernel.h")" || fail "no rust/include/kiko_kernel.h at the pin"
[ "$have_h" = "$want_h" ] || fail "kiko_kernel.h at the pin has sha256 $have_h, KERNEL.pin says $want_h"
(cd "$SRC/rust" && cargo build --release --quiet) || fail "cargo build --release of the pinned kernel"
ext=so; [ "$(uname -s)" = Darwin ] && ext=dylib
LIB="$SRC/rust/target/release/libkiko_kernel.$ext"
[ -f "$LIB" ] || fail "built library missing: $LIB"
python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import kikokernel; kikokernel.load(sys.argv[2])' \
  "$SRC/rust/python" "$LIB" || fail "kikokernel.load() of the pinned library failed (ABI 1 expected)"
printf 'KIKO_KERNEL_LIB=%s\nREX_KERNEL_PY=%s\nREX_KERNEL_COMMIT=%s\n' "$LIB" "$SRC/rust/python" "$commit" \
  > rust/run/kernel.env
echo "KERNEL: OK (kiko ${commit:0:12}, $LIB)"
