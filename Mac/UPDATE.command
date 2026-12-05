#!/bin/bash
# Update from git. Settings, logins and certificates (newsedit.*.json, data/, certs/) are untouched.
cd "$(dirname "$0")/.."
PY=".venv/bin/python"; [ -x "$PY" ] || PY="python3"
if [ -d .git ]; then git pull --ff-only && $PY run_tests.py 2>&1 | tail -3
else echo "Not a git checkout. Replace the program files with the new release and keep: newsedit.*.json  data/  certs/  models/  LOGIN.txt  .venv/"; fi
read -n 1 -s -r -p "Press any key to close."
