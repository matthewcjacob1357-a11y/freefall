#!/bin/bash
# Starts the native Routing Dashboard overlay. Kept as a fallback when the
# Swift binary is not in the bundle yet.
set -euo pipefail
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:${PATH:-/usr/bin:/bin:/usr/sbin:/sbin}"
ROOT="$(cd "$(dirname "$0")/../Resources/dashboard" && pwd)"
export PYTHONPATH="$(cd "$(dirname "$0")/../Resources/src" && pwd)${PYTHONPATH:+:$PYTHONPATH}"
PREFERRED="${FREEFALL_DASHBOARD_PORT:-8766}"
APP_ID="freefall-routing-dashboard"

python_ok() {
  local candidate="$1"
  [ -n "$candidate" ] && [ -x "$candidate" ] || return 1
  "$candidate" -c 'import sys, tomllib; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

find_python() {
  local uv="" candidate=""
  for uv in "$HOME/.local/bin/uv" /opt/homebrew/bin/uv /usr/local/bin/uv "$(command -v uv || true)"; do
    [ -n "$uv" ] && [ -x "$uv" ] || continue
    for ver in 3.12 3.11; do
      candidate="$("$uv" python find "$ver" 2>/dev/null || true)"
      if python_ok "$candidate"; then
        printf '%s\n' "$candidate"
        return 0
      fi
    done
  done
  for candidate in \
    "$HOME/.freefall/venv/bin/python" \
    "$HOME/freefall/.venv/bin/python" \
    "$(command -v python3.12 || true)" \
    "$(command -v python3.11 || true)" \
    "$(command -v python3 || true)"; do
    if python_ok "$candidate"; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  return 1
}

is_ours() {
  local port="$1"
  local body
  body="$(curl -fsS --max-time 0.6 "http://127.0.0.1:${port}/api/status" 2>/dev/null || true)"
  printf '%s' "$body" | grep -q "\"app\": \"$APP_ID\""
}

find_running() {
  local port
  for port in $(seq "$PREFERRED" $((PREFERRED + 9))); do
    if is_ours "$port"; then
      printf '%s\n' "$port"
      return 0
    fi
  done
  return 1
}

if PORT="$(find_running)"; then
  :
else
  PYTHON="$(find_python)" || {
    osascript -e 'display alert "Python 3.11 or later is required" message "macOS /usr/bin/python3 is 3.9 and cannot run Freefall. Install Python 3.11+ or uv, then open Routing Dashboard again."'
    exit 1
  }
  "$PYTHON" "$ROOT/server.py" >/tmp/freefall-routing-dashboard.log 2>&1 &
  PORT=""
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    if PORT="$(find_running)"; then
      break
    fi
    sleep 0.3
  done
  if [ -z "${PORT}" ]; then
    osascript -e 'display alert "Routing Dashboard did not start" message "See /tmp/freefall-routing-dashboard.log."'
    exit 1
  fi
fi

# The Swift overlay is the app when it was compiled on a Mac.
if [ -x "$(dirname "$0")/RoutingDashboard" ]; then
  exec "$(dirname "$0")/RoutingDashboard"
fi
open "http://127.0.0.1:${PORT}/"
