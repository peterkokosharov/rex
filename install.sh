#!/bin/sh
# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# Install ai-rex on Linux, macOS or FreeBSD into ONE folder, plus the wrappers ~/.local/bin/ai-rex and rex.
# POSIX sh only (no bash needed). No pip, no venv: Python 3 standard library only.
#
#   ./install.sh [DEST]     install or update (default DEST: ~/.local/share/ai-rex)
#   options: --bin-dir DIR (default ~/.local/bin), --no-check (skip the check after the install), --no-discover (skip the machine scan),
#            --yes (remove traces of older installs without asking), --keep-old (do not look for them)
#   remove again: ./uninstall.sh [DEST]   (or DEST/uninstall.sh)
#
# First it looks for traces of older installs (~/.config/ai-rex, old wrappers in ~/.local/bin, ...), lists them and
# removes them after one y/N question (default N). Docker images are only listed, never removed.
# The work is done by scripts/install_ai_rex.py (the same installer as on Windows), run with "python3 -I".
# DEST/rex.config is created from rex.config.example only when missing; an existing one is never overwritten.
set -eu

MIN_MAJOR=3
MIN_MINOR=12

here="$(cd "$(dirname "$0")" && pwd)"
dest=""
bin_dir="${HOME}/.local/bin"
legacy="ask"
check="yes"
discover="yes"

usage() {
    sed -n '9,12p' "$here/install.sh" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
    case "$1" in
        --no-check) check="no" ;;
        --no-discover) discover="no" ;;
        --yes) legacy="yes" ;;
        --keep-old) legacy="off" ;;
        --uninstall) shift; exec sh "$here/uninstall.sh" "$@" ;;
        --bin-dir)
            [ $# -ge 2 ] || { echo "install.sh: --bin-dir needs a folder" >&2; exit 2; }
            bin_dir="$2"
            shift ;;
        --bin-dir=*) bin_dir="${1#--bin-dir=}" ;;
        -h|--help) usage; exit 0 ;;
        -*) echo "install.sh: unknown option $1" >&2; usage >&2; exit 2 ;;
        *)
            [ -z "$dest" ] || { echo "install.sh: only one install folder, got '$dest' and '$1'" >&2; exit 2; }
            dest="$1" ;;
    esac
    shift
done
[ -n "$dest" ] || dest="${HOME}/.local/share/ai-rex"

if ! command -v python3 >/dev/null 2>&1; then
    echo "install.sh: python3 not found. ai-rex needs Python ${MIN_MAJOR}.${MIN_MINOR} or newer." >&2
    echo "  Linux Mint / Ubuntu / Debian: sudo apt install python3" >&2
    echo "  macOS: install Python from https://www.python.org/downloads/ (or: brew install python)" >&2
    echo "  FreeBSD: pkg install python3" >&2
    exit 1
fi

if ! python3 -I -c "import sys; sys.exit(0 if sys.version_info >= (${MIN_MAJOR}, ${MIN_MINOR}) else 1)" \
        </dev/null 2>/dev/null; then
    found="$(python3 -I -c 'import sys; print(sys.version.split()[0])' </dev/null 2>/dev/null || echo unknown)"
    echo "install.sh: python3 is version ${found}; ai-rex needs ${MIN_MAJOR}.${MIN_MINOR} or newer." >&2
    echo "  Install a newer Python 3 (system packages or python.org) so that 'python3' is that version." >&2
    exit 1
fi

# The installer records the login shell from SHELL (FreeBSD sh, Linux bash, macOS zsh, ...).
set -- "$dest" --bin-dir "$bin_dir" --legacy "$legacy"
[ "$check" = "yes" ] && set -- "$@" --check
[ "$discover" = "no" ] && set -- "$@" --no-discover
exec python3 -I "$here/scripts/install_ai_rex.py" "$@"
