#!/bin/bash
# Daily: read today's pairs (ClipPilot cut + editor's final cut) and write SUGGESTIONS.md. Pairs already read are skipped.
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
PY=".venv/bin/python"; [ -x "$PY" ] || PY="python3"
echo "ClipPilot - daily learning. ClipPilot cut in <learning folder>/feedback/clippilot, editor's final in <learning folder>/feedback/final (same file name)."
read -r -p "Learning folder (drag it here): " F
F="${F%\"}"; F="${F#\"}"; F="${F%\'}"; F="${F#\'}"; F="${F% }"
$PY -m newsedit_core learn feedback "$F"
echo "Done. Open SUGGESTIONS.md in that folder."
