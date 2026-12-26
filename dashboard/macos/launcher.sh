#!/bin/bash
# Starts the local routing dashboard and opens it in the default browser.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../Resources/dashboard" && pwd)"
export PYTHONPATH="$(cd "$(dirname "$0")/../Resources/src" && pwd)${PYTHONPATH:+:$PYTHONPATH}"
PORT="${FREEFALL_DASHBOARD_PORT:-8766}"
PYTHON=""
for candidate in \
  "$HOME/.freefall/venv/bin/python" \
  "$HOME/freefall/.venv/bin/python" \
  "$(command -v python3 || true)"; do
  if [ -n "$candidate" ] && [ -x "$candidate" ]; then
    PYTHON="$candidate"
    break
  fi
done
if [ -z "$PYTHON" ]; then
  osascript -e 'display alert "Python 3 is required" message "Install Python 3, then open Routing Dashboard again."'
  exit 1
fi
if ! curl -fsS "http://127.0.0.1:${PORT}/api/status" >/dev/null 2>&1; then
  "$PYTHON" "$ROOT/server.py" >/tmp/freefall-routing-dashboard.log 2>&1 &
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    curl -fsS "http://127.0.0.1:${PORT}/" >/dev/null 2>&1 && break
    sleep 0.3
  done
fi
open "http://127.0.0.1:${PORT}/"
