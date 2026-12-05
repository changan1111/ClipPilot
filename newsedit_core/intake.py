"""Getting clips into the screen: drag-and-drop by name, pasted paths, the Mac file chooser. From V3, tightened.

A browser only tells a page the NAME of a dropped file, never where it is. So the server looks the name up (Spotlight's `mdfind` on a Mac,
a folder walk elsewhere) and offers only files that are inside the configured media folders and look like media. Pasted paths are
checked the same way. Nothing here ever lets the browser pick a folder to write to.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

MAX_NAMES = 20
MAX_PATHS = 30
MAX_MATCHES = 6
WALK_LIMIT = 100000         # files looked at per media folder by the fallback search (Windows has no mdfind)


def norm_folder(p: str, windows: bool | None = None) -> str:
    """V3: accept smb:// afp:// cifs:// server URLs and turn them into the path the share gets when mounted on a Mac
    (smb://SERVER/SHARE/SUB -> /Volumes/SHARE/SUB). Everything else is returned unchanged (trailing slash removed)."""
    p = str(p or "").strip()
    m = re.match(r"^(?:smb|afp|cifs)://([^/]+)/(.+)$", p, re.I)
    if m:
        p = ("\\\\" + m.group(1) + "\\" + m.group(2).replace("/", "\\")) if (os.name == "nt" if windows is None else windows) else "/Volumes/" + m.group(2)
    if re.match(r"^[A-Za-z]:[\\/]?$", p):          # a drive root such as C:\ keeps its slash
        return p
    return p.rstrip("/\\") or p


def _is_media(p: Path, media_ext) -> bool:
    return p.suffix.lower() in media_ext


def _mdfind(name: str, root: str) -> list[str]:
    safe = str(name).replace('"', "").replace("\\", "")
    try:
        r = subprocess.run(["mdfind", "-onlyin", root, f'kMDItemFSName == "{safe}"'], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return []
    return [ln for ln in r.stdout.splitlines() if ln.strip()] if r.returncode == 0 else []


def _walk(name: str, root: str) -> list[str]:
    out, seen = [], 0
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            seen += 1
            if f == name:
                out.append(os.path.join(dirpath, f))
        if seen > WALK_LIMIT or len(out) >= MAX_MATCHES:
            break
    return out


def resolve_names(names, media_roots, inside, media_ext) -> dict:
    """{dropped name: [matching paths inside the media folders]} (at most MAX_MATCHES each)."""
    out: dict = {}
    for name in list(names)[:MAX_NAMES]:
        name = os.path.basename(str(name))
        if not name or name in out:
            continue
        found: list[str] = []
        for root in media_roots:
            if not Path(root).is_dir():
                continue
            for p in (_mdfind(name, root) or _walk(name, root)):
                pp = Path(p)
                if pp.name == name and pp.is_file() and _is_media(pp, media_ext) and inside(pp, media_roots) and str(pp) not in found:
                    found.append(str(pp))
            if len(found) >= MAX_MATCHES:
                break
        out[name] = [{"path": p, "name": name, "size": os.path.getsize(p)} for p in found[:MAX_MATCHES]]
    return out


def verify_paths(paths, media_roots, inside, media_ext) -> list[dict]:
    """Pasted paths (Finder: select clips, Option+Command+C, paste). Each is accepted only if it is a media file inside a media folder."""
    out = []
    for raw in [str(p).strip().strip("'\"") for p in list(paths)[:MAX_PATHS]]:
        p = Path(raw)
        ok = bool(raw) and p.is_absolute() and p.is_file() and _is_media(p, media_ext) and inside(p, media_roots)
        out.append({"path": str(p) if ok else raw, "name": p.name, "ok": ok, "size": p.stat().st_size if ok else None})
    return out


def pick_files(prompt: str = "ADD MEDIA - select clip(s)") -> list[str]:
    """The Mac's own file chooser (it opens on the machine the server runs on, so only offer it to a browser on that machine).
    Returns [] on cancel or when no chooser is available. On Windows it is the standard Open dialog (PowerShell)."""
    if os.name == "nt":
        ps = ("Add-Type -AssemblyName System.Windows.Forms; $d = New-Object System.Windows.Forms.OpenFileDialog; "
              "$d.Multiselect = $true; $d.Title = '%s'; if ($d.ShowDialog() -eq 'OK') { $d.FileNames }") % prompt.replace("'", "")
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps], capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.SubprocessError):
            return []
        return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()] if r.returncode == 0 else []
    script = ('set fs to choose file with prompt "%s" with multiple selections allowed\n'
              'set plist to ""\nrepeat with f in fs\n  set plist to plist & POSIX path of f & "\\n"\nend repeat\nreturn plist') % prompt
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.SubprocessError):
        return []
    return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()] if r.returncode == 0 else []


def open_file(path) -> bool:
    """Hand a file to the app that owns its type (a .fcpxml opens in Final Cut Pro on a Mac, as in V3; on Windows in whatever program
    is set for .fcpxml, such as DaVinci Resolve). Opens on the screen of the machine the server runs on, so callers offer it only
    to a browser on that machine. False on any other system, or when the system has no program for the file."""
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        elif os.name == "nt":
            os.startfile(str(path))                      # noqa: S606 - the file is one this program wrote
        else:
            return False
    except OSError:
        return False
    return True
