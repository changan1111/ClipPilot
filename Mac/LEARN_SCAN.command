#!/bin/bash
# Learn the editing style from finished videos. Can be stopped (Ctrl+C) and run again: it continues where it stopped.
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
PY=".venv/bin/python"; [ -x "$PY" ] || PY="python3"
echo "ClipPilot - learn the editing style from finished videos"
echo "The learning folder must have a best_videos folder with one sub-folder per story type."
read -r -p "Learning folder (drag it here): " F
F="${F%\"}"; F="${F#\"}"; F="${F%\'}"; F="${F#\'}"; F="${F% }"
$PY -m newsedit_core learn scan "$F"
echo "Done. Open PATTERNS.md in that folder."
