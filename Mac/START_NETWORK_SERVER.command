#!/bin/bash
# The newsroom server: other editors open the address it prints. HTTPS and a sign-in are required.
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
# first run: make the private Python environment with numpy if it is missing (SETUP.command does the same)
if [ ! -x .venv/bin/python ]; then
  echo "First run: installing numpy (one time, needs internet)..."
  python3 -m venv .venv && .venv/bin/python -m pip install -q -r requirements.txt
fi
PY=".venv/bin/python"; [ -x "$PY" ] || PY="python3"
if [ ! -f newsedit.network.json ]; then $PY NewsEditStrong.py init --config newsedit.network.json --network; fi
if [ -z "$($PY NewsEditStrong.py users list --config newsedit.network.json | grep -v 'No local')" ]; then
  echo "Nobody can sign in yet. Create the first login."
  read -p "Name: " u
  [ -n "$u" ] && $PY NewsEditStrong.py users add "$u" --role admin --config newsedit.network.json
fi
$PY NewsEditStrong.py --network
