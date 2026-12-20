#!/bin/bash
# Build a Debian/Ubuntu package for ai-rex (Python runtime + optional native helper).
# Usage: ./packaging/build-deb.sh [version]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# Single version source: ai_runtime_rex/__init__.py (__version__)
SRC_VERSION="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$ROOT/ai_runtime_rex/__init__.py" | head -n 1)"
VERSION="${1:-${VERSION:-$SRC_VERSION}}"
[ -n "$VERSION" ] || { echo "cannot determine version" >&2; exit 1; }
ARCH="${ARCH:-amd64}"
BUILD="$ROOT/build-deb"
STAGE="$BUILD/stage"
DIST="$ROOT/dist"
PYDIR="$STAGE/usr/lib/python3/dist-packages"
DEB="$DIST/ai-rex_${VERSION}_${ARCH}.deb"

rm -rf "$BUILD"
mkdir -p "$STAGE/DEBIAN" "$STAGE/usr/bin" \
         "$PYDIR/ai_runtime_rex/core/native" "$STAGE/usr/share/doc/ai-rex" "$DIST"

echo "==> Building native helper"
g++ -std=c++17 -O2 -fPIC -shared -pthread \
    "$ROOT/native/rex_native.cpp" -o "$PYDIR/ai_runtime_rex/core/native/librex_native.so"

echo "==> Staging Python modules"
cp -a "$ROOT/runtime" "$PYDIR/"
# runtime/__main__.py imports ai_runtime_rex on every start
cp -a "$ROOT/ai_runtime_rex" "$PYDIR/"
# kikolib: the pinned PyPI wheel unpacked as the top-level package "kikolib" (+ dist-info); follow-up: a separate
# python3-kikolib package instead of carrying it here
"${PYTHON:-python3}" -I "$ROOT/scripts/kikolib_wheel.py" extract "$PYDIR"
KIKOLIB_VERSION="$("${PYTHON:-python3}" -I "$ROOT/scripts/kikolib_wheel.py" version | tr -d '\r')"  # the pin, one source
# py_vision_free (the toolkit of "rex cli"): a local copy, never downloaded
"${PYTHON:-python3}" -I "$ROOT/scripts/pyvision_local.py" extract "$PYDIR"
# rexlib as the top-level package "rexlib" (the engine imports it from rexlib step S2 on)
cp -a "$ROOT/rexlib/rexlib" "$PYDIR/"
# rex_mcp (the MCP client library), same layout
cp -a "$ROOT/rex_mcp/rex_mcp" "$PYDIR/"
# rex_tools (permission rules, guard, tools), same layout
cp -a "$ROOT/rex_tools/rex_tools" "$PYDIR/"
find "$PYDIR" -type d -name __pycache__ -prune -exec rm -rf {} +

cat > "$STAGE/usr/bin/ai-rex" <<'EOF'
#!/bin/sh
# Launch ai-rex from the system Python; modules live in /usr/lib/python3/dist-packages.
PYTHONPATH=/usr/lib/python3/dist-packages${PYTHONPATH:+:$PYTHONPATH}
export PYTHONPATH
exec python3 -P -m runtime "$@"
EOF
chmod 0755 "$STAGE/usr/bin/ai-rex"

# rex: "rex doctor", "rex rt" (same mechanism as ai-rex)
cat > "$STAGE/usr/bin/rex" <<'EOF'
#!/bin/sh
# rex launcher: rex rt = the rexlib prompt, rex rt ARGS = ai-rex ARGS, rex doctor, rex help.
PYTHONPATH=/usr/lib/python3/dist-packages${PYTHONPATH:+:$PYTHONPATH}
export PYTHONPATH
if [ "${1-}" = rt ] && { [ "$#" -eq 1 ] || { [ "$#" -eq 2 ] && [ -z "$2" ]; }; }; then exec python3 -P -m ai_runtime_rex.rt; fi
if [ "${1-}" = rt ]; then shift; exec python3 -P -m runtime "$@"; fi
exec python3 -P -m ai_runtime_rex.cli.launch "$@"
EOF
chmod 0755 "$STAGE/usr/bin/rex"

install -m 0644 "$ROOT/README.md"  "$STAGE/usr/share/doc/ai-rex/README.md"
install -m 0644 "$ROOT/LICENSE"    "$STAGE/usr/share/doc/ai-rex/copyright"
install -m 0644 "$ROOT/native/README.md" "$STAGE/usr/share/doc/ai-rex/native.md"
install -m 0644 "$ROOT/rex.config.example" "$STAGE/usr/share/doc/ai-rex/rex.config.example"

cat > "$STAGE/DEBIAN/control" <<EOF
Package: ai-rex
Version: $VERSION
Section: devel
Priority: optional
Architecture: $ARCH
Maintainer: Peter Kokosharov <peter.kokosharov@gmail.com>
Depends: python3 (>= 3.12)
Replaces: rex (<< 0.4~)
Breaks: rex (<< 0.4~)
Description: AI agent runtime with a JSON-lines bridge
 ai-rex is the Python runtime driven by the C++ TUI and other front-ends over stdin/stdout.
 This package installs the 'ai-rex' and 'rex' commands, the runtime/ai_runtime_rex modules, the pinned kikolib $KIKOLIB_VERSION, py_vision_free (the toolkit of rex cli) and the
 optional native helper as /usr/lib/python3/dist-packages/ai_runtime_rex/core/native/librex_native.so.
EOF

echo "==> Building $DEB"
dpkg-deb --root-owner-group --build "$STAGE" "$DEB"
dpkg-deb --contents "$DEB" | sed -n '1,12p'
echo "==> Done: $DEB"
