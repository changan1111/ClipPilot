#!/bin/bash
# One editor, this Mac only. Double-click to start; the browser opens by itself. Close this window to stop.
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
# first run: make the private Python environment with numpy if it is missing (SETUP.command does the same)
if [ ! -x .venv/bin/python ]; then
  echo "First run: installing numpy (one time, needs internet)..."
  python3 -m venv .venv && .venv/bin/python -m pip install -q -r requirements.txt
fi
PY=".venv/bin/python"; [ -x "$PY" ] || PY="python3"
$PY NewsEditStrong.py
