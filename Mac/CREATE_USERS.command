#!/bin/bash
# Creates the users listed in users.txt in one go (double-click, or:  bash CREATE_USERS.command).
# Also: bash CREATE_USERS.command NAME [PASSWORD] [admin|editor]   creates just that one user.
# Needs nothing else: it prepares the private Python environment and the settings file if they are missing.
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
xattr -dr com.apple.quarantine . 2>/dev/null
CFG=newsedit.network.json
if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c "import numpy" 2>/dev/null; then
  echo "Preparing Python (one time, needs internet)..."
  python3 -m venv .venv && .venv/bin/python -m pip install -q --upgrade pip && .venv/bin/python -m pip install -q -r requirements.txt \
    || { echo "Python packages did not install. Check the internet and run again."; read -n 1 -s -r -p "Press any key."; exit 1; }
fi
PY=".venv/bin/python"; [ -x "$PY" ] || PY="python3"
[ -f "$CFG" ] || $PY NewsEditStrong.py init --config "$CFG" --network >/dev/null || { echo "Could not write the settings."; exit 1; }
genpw() { $PY -c "import secrets; a='abcdefghjkmnpqrstuvwxyz23456789'; print('-'.join(''.join(secrets.choice(a) for _ in range(4)) for _ in range(3)))"; }
OUT=USERS_CREATED.txt
add() {  # name role password
  local n="$1" r="${2:-editor}" p="$3"
  case "$r" in admin|editor) ;; *) echo "  skipped $n: role must be admin or editor"; return;; esac
  if $PY NewsEditStrong.py users list --config "$CFG" 2>/dev/null | grep -qw -- "$n"; then echo "  $n already exists (left unchanged)"; return; fi
  [ -n "$p" ] || p="$(genpw)"
  if $PY NewsEditStrong.py users add "$n" --role "$r" --password "$p" --config "$CFG" >/dev/null; then
    echo "  created  $n  ($r)  password: $p"; printf 'User: %s   Role: %s   Password: %s\n' "$n" "$r" "$p" >> "$OUT"
  else echo "  could not create $n"; fi
}
echo "Creating users..."
if [ $# -ge 1 ]; then add "$1" "${3:-editor}" "$2"
else
  [ -f users.txt ] || { echo "users.txt not found."; exit 1; }
  while IFS=, read -r n r p; do
    n="$(echo "$n" | xargs)"; r="$(echo "$r" | xargs)"; p="$(echo "$p" | xargs)"
    case "$n" in ""|\#*) continue;; esac
    add "$n" "${r:-editor}" "$p"
  done < users.txt
fi
[ -f "$OUT" ] && chmod 600 "$OUT"
echo; echo "Done. New passwords are also saved in $OUT (only you can read it)."
echo "Start the server with INSTALL_AND_START.command (or START_NETWORK_SERVER.command)."
read -n 1 -s -r -p "Press any key to close."
