#!/bin/bash
# ONE CLICK. Double-click this file (first time: right-click, Open, Open).
# It installs what is needed, creates the first login, starts the server and opens the browser.
# Run it again any time: it only installs what is missing and never makes a second login.
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
chmod +x *.command 2>/dev/null
xattr -dr com.apple.quarantine . 2>/dev/null
CFG=newsedit.network.json
URL="https://127.0.0.1:8765"
stop() { echo; read -n 1 -s -r -p "Press any key to close."; exit 1; }

echo "CLIPPILOT 7.6 - one-click install and start"
echo "------------------------------------------------------------"

# 1. Python 3.11+
if ! command -v python3 >/dev/null; then
  echo "Python 3 is missing. In Terminal run:  xcode-select --install   (or: brew install python)"; stop; fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "Python 3.11 or newer is needed. In Terminal run:  brew install python"; stop; fi

# 2. ffmpeg (installed for you when Homebrew is present)
if ! command -v ffmpeg >/dev/null; then
  if command -v brew >/dev/null; then echo "Installing ffmpeg (a few minutes, one time)..."; brew install ffmpeg
  else echo "ffmpeg is missing. Install Homebrew from https://brew.sh, then run this file again."; stop; fi
  command -v ffmpeg >/dev/null || { echo "ffmpeg did not install."; stop; }
fi

# 3. Python packages (numpy) in a private environment inside this folder
if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c "import numpy" 2>/dev/null; then
  echo "Installing the Python packages (one time, needs internet)..."
  rm -rf .venv
  python3 -m venv .venv && .venv/bin/python -m pip install -q --upgrade pip && .venv/bin/python -m pip install -q -r requirements.txt \
    || { echo "The Python packages did not install. Check the internet connection and run this file again."; stop; }
fi
PY=".venv/bin/python"

# 3b. Optional: light local speech timing (small Whisper model, one-time download). Failing here never stops the install.
if ! .venv/bin/python -c "from newsedit_core.words import available; import sys; sys.exit(0 if available() else 1)" 2>/dev/null; then
  echo "Installing the optional speech timing (one time, needs internet, about 150 MB)..."
  if .venv/bin/python -m pip install -q -r requirements-speech.txt >install_speech.log 2>&1; then
    .venv/bin/python -m newsedit_core.words 2>>install_speech.log | tee -a install_speech.log
  else
    echo "speech timing not installed: the packages did not install (see install_speech.log). It is optional."
  fi
fi

# 3c. Optional: shot-size variety for Auto Shots (scikit-image). Failing here never stops the install.
if ! .venv/bin/python -c "import skimage" 2>/dev/null; then
  echo "Installing the optional shot-size variety (one time, needs internet)..."
  if .venv/bin/python -m pip install -q -r requirements-vision.txt >install_vision.log 2>&1; then
    echo "shot-size variety installed."
  else
    echo "shot-size variety not installed: the packages did not install (see install_vision.log). It is optional."
  fi
fi

# 4. Settings file (HTTPS, sign-in required)
if [ ! -f "$CFG" ]; then $PY NewsEditStrong.py init --config "$CFG" --network >/dev/null || { echo "Could not write the settings."; stop; }; fi

# 5. First login, only when nobody has one yet
if [ -z "$($PY NewsEditStrong.py users list --config "$CFG" | grep -v 'No local')" ]; then
  PW=$($PY -c "import secrets; a='abcdefghjkmnpqrstuvwxyz23456789'; print('-'.join(''.join(secrets.choice(a) for _ in range(4)) for _ in range(3)))")
  $PY NewsEditStrong.py users add editor --role admin --password "$PW" --config "$CFG" >/dev/null || { echo "Could not create the login."; stop; }
  printf 'CLIPPILOT 7.6 - first login\nUser name: editor\nPassword:  %s\nAddress:   %s\n\nChange the password any time with MANAGE_USERS.command (action: passwd, name: editor).\nIf you changed it, this file is out of date: delete it.\n' "$PW" "$URL" > LOGIN.txt
  chmod 600 LOGIN.txt
  NEWLOGIN=1
fi

echo
echo "============================================================"
if [ -n "$NEWLOGIN" ]; then
  echo "  FIRST LOGIN (also saved in LOGIN.txt in this folder)"
else
  echo "  LOGIN: user name  editor  (password: see LOGIN.txt)"
fi
[ -f LOGIN.txt ] && sed -n '2,3p' LOGIN.txt | sed 's/^/    /'
echo "  Address: $URL"
echo "  The first visit shows a certificate warning: choose to continue."
echo "============================================================"
echo
# One-click comfort: put the password on the clipboard and show it in a dialog, so the editor only has to paste it.
if [ -f LOGIN.txt ]; then
  LPW="$(sed -n 's/^Password: *//p' LOGIN.txt | head -1)"
  if [ -n "$LPW" ]; then
    printf '%s' "$LPW" | pbcopy 2>/dev/null && echo "  The password is copied: in the browser, type  editor  and paste (Command+V)."
    if [ -n "$NEWLOGIN" ]; then
      osascript -e "display dialog \"ClipPilot is starting.\\n\\nUser name:  editor\\nPassword:  $LPW\\n\\nThe password is already copied: paste it with Command+V. It is also saved in LOGIN.txt.\" with title \"ClipPilot first login\" buttons {\"OK\"} default button \"OK\" giving up after 600" >/dev/null 2>&1 &
    fi
  fi
fi

# 6. Machine check (informational), then open the browser and start the server. Close this window to stop.
$PY NewsEditStrong.py --network --doctor 2>&1 | tail -n 14
echo
( sleep 6; if [ -d "/Applications/Google Chrome.app" ]; then open -a "Google Chrome" "$URL"; else open "$URL"; fi ) >/dev/null 2>&1 &
$PY NewsEditStrong.py --network
