#!/bin/sh
# Build Routing Dashboard.app: a floating "Control computer" overlay.
# On Apple Silicon macOS this compiles the Swift app. Run it on the Mac:
#   sh scripts/build_routing_dashboard_app.sh
#   open "dist/Routing Dashboard.app"
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/dist/Routing Dashboard.app"
rm -rf "$OUT"
mkdir -p "$OUT/Contents/MacOS" "$OUT/Contents/Resources/dashboard/static" "$OUT/Contents/Resources/src"
cp "$ROOT/dashboard/macos/Info.plist" "$OUT/Contents/Info.plist"
cp "$ROOT/dashboard/server.py" "$OUT/Contents/Resources/dashboard/server.py"
cp "$ROOT/dashboard/static/index.html" "$OUT/Contents/Resources/dashboard/static/index.html"
cp -R "$ROOT/src/freefall" "$OUT/Contents/Resources/src/freefall"
find "$OUT/Contents/Resources/src" -name '__pycache__' -type d -prune -exec rm -rf {} +

if [ "$(uname -s)" = Darwin ] && command -v swiftc >/dev/null 2>&1; then
  SDK="$(xcrun --show-sdk-path)"
  ARCH="$(uname -m)"
  swiftc -O -parse-as-library \
    -sdk "$SDK" -target "${ARCH}-apple-macos14.0" \
    -framework AppKit -framework SwiftUI -framework Speech -framework AVFoundation \
    "$ROOT/dashboard/macos/src/RoutingDashboard.swift" \
    -o "$OUT/Contents/MacOS/RoutingDashboard"
  chmod 755 "$OUT/Contents/MacOS/RoutingDashboard"
  codesign --force --sign - --entitlements "$ROOT/dashboard/macos/RoutingDashboard.entitlements" "$OUT" >/dev/null
else
  # Linux CI can still pack the sources; the Mac build produces the binary.
  cp "$ROOT/dashboard/macos/launcher.sh" "$OUT/Contents/MacOS/launcher"
  chmod 755 "$OUT/Contents/MacOS/launcher"
  /usr/libexec/PlistBuddy -c 'Set :CFBundleExecutable launcher' "$OUT/Contents/Info.plist" 2>/dev/null \
    || python3 - "$OUT/Contents/Info.plist" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
p.write_text(p.read_text().replace("<string>RoutingDashboard</string>", "<string>launcher</string>", 1))
PY
  mkdir -p "$OUT/Contents/Resources/macos-src"
  cp "$ROOT/dashboard/macos/src/RoutingDashboard.swift" "$OUT/Contents/Resources/macos-src/"
  echo "Swift overlay compiles on macOS. On this machine the bundle uses the launcher fallback."
fi

mkdir -p "$ROOT/dist"
(
  cd "$ROOT/dist"
  rm -f "Routing-Dashboard-macOS.zip"
  zip -qry "Routing-Dashboard-macOS.zip" "Routing Dashboard.app"
)
echo "Wrote $ROOT/dist/Routing-Dashboard-macOS.zip"
echo "On an Apple Silicon Mac: sh scripts/build_routing_dashboard_app.sh && open \"dist/Routing Dashboard.app\""
