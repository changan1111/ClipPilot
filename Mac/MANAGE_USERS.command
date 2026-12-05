#!/bin/bash
# Add, disable or revoke logins for the network server. Double-click it.
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
PY=".venv/bin/python"; [ -x "$PY" ] || PY="python3"
CFG=newsedit.network.json; [ -f "$CFG" ] || CFG=newsedit.web.json
$PY NewsEditStrong.py users list --config "$CFG"
echo
echo "Actions: add  passwd  remove  disable  enable  revoke  unrevoke  offline-list  offline-clear   (blank = quit)"
while true; do
  read -p "action: " act; [ -z "$act" ] && break
  case "$act" in offline-list) $PY NewsEditStrong.py users offline-list --config "$CFG";; *)
    read -p "name: " nm; $PY NewsEditStrong.py users "$act" "$nm" --config "$CFG";; esac
done
