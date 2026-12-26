#!/bin/sh
# Build Routing Dashboard.app and a zip the user can download onto a Mac.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/dist/Routing Dashboard.app"
rm -rf "$OUT"
mkdir -p "$OUT/Contents/MacOS" "$OUT/Contents/Resources/dashboard/static"
cp "$ROOT/dashboard/macos/Info.plist" "$OUT/Contents/Info.plist"
cp "$ROOT/dashboard/macos/launcher.sh" "$OUT/Contents/MacOS/launcher"
chmod 755 "$OUT/Contents/MacOS/launcher"
cp "$ROOT/dashboard/server.py" "$OUT/Contents/Resources/dashboard/server.py"
cp "$ROOT/dashboard/static/index.html" "$OUT/Contents/Resources/dashboard/static/index.html"
mkdir -p "$OUT/Contents/Resources/src"
cp -R "$ROOT/src/freefall" "$OUT/Contents/Resources/src/freefall"
find "$OUT/Contents/Resources/src" -name '__pycache__' -type d -prune -exec rm -rf {} +
mkdir -p "$ROOT/dist"
(
  cd "$ROOT/dist"
  rm -f "Routing-Dashboard-macOS.zip"
  zip -qry "Routing-Dashboard-macOS.zip" "Routing Dashboard.app"
)
echo "Wrote $ROOT/dist/Routing-Dashboard-macOS.zip"
