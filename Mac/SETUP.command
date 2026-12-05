#!/bin/bash
# First-time setup: checks this Mac, installs what is missing, makes the settings file. Double-click it.
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
chmod +x *.command 2>/dev/null
xattr -dr com.apple.quarantine . 2>/dev/null
if ! command -v python3 >/dev/null; then
  echo "Python 3 is missing. Run: xcode-select --install   (or brew install python)"; read -n 1 -s -r -p "Press any key."; exit 1; fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "Python 3.11 or newer is needed. Run: brew install python"; read -n 1 -s -r -p "Press any key."; exit 1; fi
if ! command -v ffmpeg >/dev/null; then
  echo "ffmpeg is missing."
  if command -v brew >/dev/null; then
    read -p "Install it now with Homebrew? [y/N] " a
    [ "$a" = "y" ] && brew install ffmpeg
  else echo "Install Homebrew from https://brew.sh then run: brew install ffmpeg"; fi
fi
# a private Python environment for numpy (Homebrew Python refuses system-wide pip installs)
if [ ! -x .venv/bin/python ]; then python3 -m venv .venv && .venv/bin/python -m pip install -q -r requirements.txt; fi
PY=".venv/bin/python"; [ -x "$PY" ] || PY="python3"
$PY NewsEditStrong.py --doctor
echo
echo "Setup finished. Double-click START_LOCAL.command to begin (one editor)."
echo "For the newsroom server: START_NETWORK_SERVER.command."
read -n 1 -s -r -p "Press any key to close."
