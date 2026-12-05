#!/bin/bash
# Builds "NEWS EDIT STRONG.app" on the Desktop (drag it to the Dock). It points at this folder: do not move the folder afterwards.
cd "$(dirname "$0")/.."
SRC="$(pwd)"
APP="$HOME/Desktop/NEWS EDIT STRONG.app"
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS"
cat > "$APP/Contents/MacOS/NEWS EDIT STRONG" <<LAUNCH
#!/bin/bash
export PATH="/opt/homebrew/bin:/usr/local/bin:\$PATH"
cd "$SRC"
PY=".venv/bin/python"; [ -x "\$PY" ] || PY="python3"
\$PY NewsEditStrong.py
LAUNCH
chmod +x "$APP/Contents/MacOS/NEWS EDIT STRONG"
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>NEWS EDIT STRONG</string>
<key>CFBundleExecutable</key><string>NEWS EDIT STRONG</string>
<key>CFBundleIdentifier</key><string>local.newseditstrong</string>
<key>CFBundleVersion</key><string>4.0.0</string>
<key>NSDesktopFolderUsageDescription</key><string>Stage and playout folders on the Desktop.</string>
<key>NSNetworkVolumesUsageDescription</key><string>NAS media and playout.</string>
</dict></plist>
PLIST
xattr -cr "$APP" 2>/dev/null
echo "Created: $APP (points at $SRC)"
read -n 1 -s -r -p "Press any key to close."
