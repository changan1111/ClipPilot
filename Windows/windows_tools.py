"""ClipPilot on Windows (and any system with Python): the installer, the user tools and the start commands behind the .bat files.

The .bat files only find Python and call this file, so the steps are the same ones INSTALL_AND_START.command does on a Mac:
    install        one click: check Python and ffmpeg, make the private environment (.venv), install the packages and the two optional
                   extras, write the settings, make the first login, run the machine check, open Chrome, start the server
    network        start the newsroom server (HTTPS, sign-in); makes the first login when nobody has one
    local          one editor on this computer, no sign-in
    manage-users   add, change or remove logins (menu)
    learn-daily    read today's ClipPilot cut + editor's final pairs and write SUGGESTIONS.md
    learn          learn the editing style from a folder of finished videos
    create-users   create the users listed in users.txt (or: create-users NAME [PASSWORD] [admin|editor])
"""
from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent   # the project folder (this file lives in Windows/)
IS_WIN = os.name == "nt"
CFG = "newsedit.network.json"
URL = "https://127.0.0.1:8765"
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def version() -> str:
    sys.path.insert(0, str(HERE))
    from newsedit_core import __version__
    return __version__


def venv_python() -> Path:
    return HERE / ".venv" / ("Scripts/python.exe" if IS_WIN else "bin/python")


def env() -> dict:
    e = dict(os.environ)
    e["PYTHONUTF8"] = "1"                                   # Windows: UTF-8 for every file and console, in this program and its children
    e["PYTHONIOENCODING"] = "utf-8"
    if IS_WIN:                                              # a winget install of ffmpeg is on the PATH only after a restart: add its link folder
        local = os.environ.get("LOCALAPPDATA")
        if local:
            e["PATH"] = str(Path(local) / "Microsoft" / "WinGet" / "Links") + os.pathsep + e.get("PATH", "")
    return e


def run(args, **kw) -> subprocess.CompletedProcess:
    kw.setdefault("cwd", str(HERE))
    kw.setdefault("env", env())
    return subprocess.run([str(a) for a in args], **kw)


def py(*args, **kw) -> subprocess.CompletedProcess:
    return run([venv_python(), "-X", "utf8", *args], **kw)


def clippilot(*args, **kw) -> subprocess.CompletedProcess:
    return py("NewsEditStrong.py", *args, **kw)


def pause(msg: str = "Press Enter to close.") -> None:
    try:
        input(msg)
    except EOFError:
        pass


def fail(msg: str) -> int:
    print("\n" + msg)
    pause()
    return 1


def genpw() -> str:
    return "-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(3))


def which(tool: str) -> str | None:
    return shutil.which(tool, path=env().get("PATH"))


# ---------------------------------------------------------------------------------------------- steps

def check_python() -> str | None:
    if sys.version_info < (3, 11):
        return ("Python 3.11 or newer is needed (this is %d.%d). Install it with:  winget install Python.Python.3.12  "
                "(or from python.org, ticking 'Add python.exe to PATH'), then run this file again." % sys.version_info[:2])
    return None


def ensure_ffmpeg() -> str | None:
    if which("ffmpeg") and which("ffprobe"):
        return None
    if IS_WIN and shutil.which("winget"):
        print("Installing ffmpeg (a few minutes, one time)...")
        run(["winget", "install", "--id", "Gyan.FFmpeg", "-e", "--accept-source-agreements", "--accept-package-agreements"])
        if which("ffmpeg") and which("ffprobe"):
            return None
        return ("ffmpeg was installed but this window cannot see it yet. Close this window and run this file again.")
    return "ffmpeg is missing. Install it (Windows: winget install Gyan.FFmpeg; Mac: brew install ffmpeg), then run this file again."


def ensure_venv() -> str | None:
    vp = venv_python()
    if vp.exists() and py("-c", "import numpy", capture_output=True).returncode == 0:
        return None
    print("Installing the Python packages (one time, needs internet)...")
    shutil.rmtree(HERE / ".venv", ignore_errors=True)
    if run([sys.executable, "-m", "venv", ".venv"]).returncode != 0:
        return "Could not make the private Python environment (.venv)."
    if py("-m", "pip", "install", "-q", "--upgrade", "pip").returncode != 0 or \
            py("-m", "pip", "install", "-q", "-r", "requirements.txt").returncode != 0:
        return "The Python packages did not install. Check the internet connection and run this file again."
    return None


def optional_extras() -> None:
    """Speech timing and shot-size variety: failing here never stops the install."""
    if py("-c", "from newsedit_core.words import available; import sys; sys.exit(0 if available() else 1)", capture_output=True).returncode != 0:
        print("Installing the optional speech timing (one time, needs internet, about 150 MB)...")
        with open(HERE / "install_speech.log", "w", encoding="utf-8") as log:
            ok = py("-m", "pip", "install", "-q", "-r", "requirements-speech.txt", stdout=log, stderr=subprocess.STDOUT).returncode == 0
            if ok:
                py("-m", "newsedit_core.words", stdout=log, stderr=subprocess.STDOUT)
        print("speech timing " + ("installed." if ok else "not installed (see install_speech.log). It is optional."))
    if py("-c", "import skimage", capture_output=True).returncode != 0:
        print("Installing the optional shot-size variety (one time, needs internet)...")
        with open(HERE / "install_vision.log", "w", encoding="utf-8") as log:
            ok = py("-m", "pip", "install", "-q", "-r", "requirements-vision.txt", stdout=log, stderr=subprocess.STDOUT).returncode == 0
        print("shot-size variety " + ("installed." if ok else "not installed (see install_vision.log). It is optional."))


def ensure_settings(network: bool = True) -> bool:
    name = CFG if network else "newsedit.web.json"
    if (HERE / name).is_file():
        return True
    return clippilot("init", "--config", name, *(["--network"] if network else []), capture_output=True).returncode == 0


def existing_users() -> list[str]:
    r = clippilot("users", "list", "--config", CFG, capture_output=True, text=True, encoding="utf-8", errors="replace")
    text = r.stdout or ""
    if r.returncode != 0 or "No local" in text:
        return []
    return [ln.strip() for ln in text.splitlines() if ln.strip()]


def user_exists(name: str) -> bool:
    import re
    return any(re.search(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", ln) for ln in existing_users())


def first_login() -> str | None:
    """Makes the first login when nobody has one. -> the password when a login was made now."""
    if existing_users():
        return None
    pw = genpw()
    if clippilot("users", "add", "editor", "--role", "admin", "--password", pw, "--config", CFG, capture_output=True).returncode != 0:
        raise RuntimeError("Could not create the login.")
    (HERE / "LOGIN.txt").write_text(
        f"CLIPPILOT {version()} - first login\nUser name: editor\nPassword:  {pw}\nAddress:   {URL}\n\n"
        "Change the password any time with MANAGE_USERS (action: passwd, name: editor).\n"
        "If you changed it, this file is out of date: delete it.\n", encoding="utf-8")
    return pw


def to_clipboard(text: str) -> bool:
    cmd = ["clip"] if IS_WIN else (["pbcopy"] if shutil.which("pbcopy") else None)
    if not cmd:
        return False
    try:
        return subprocess.run(cmd, input=text.encode("ascii", "ignore"), check=False).returncode == 0
    except OSError:
        return False


def allow_firewall() -> None:
    """Windows asks once ('allow access?') when the server starts. This tries to add the rule quietly (needs an administrator; harmless if not)."""
    if not IS_WIN:
        return
    rule = "ClipPilot server"
    if subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={rule}"], capture_output=True).returncode == 0:
        return
    r = subprocess.run(["netsh", "advfirewall", "firewall", "add", "rule", f"name={rule}", "dir=in", "action=allow",
                        f"program={venv_python()}", "enable=yes", "profile=private,domain", "protocol=TCP"], capture_output=True)
    if r.returncode == 0:
        print("Windows Firewall: other editors on the network are allowed to reach the server.")
    else:
        print("Windows Firewall: when Windows asks whether to allow Python, choose Private networks, then Allow access.")


def find_chrome() -> str | None:
    if IS_WIN:
        for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(var)
            if base and (Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe").is_file():
                return str(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")
        return None
    return shutil.which("google-chrome") or shutil.which("chromium")


def open_browser_later(url: str, seconds: float = 6.0) -> None:
    def go():
        chrome = find_chrome()
        try:
            if chrome:
                subprocess.Popen([chrome, url])
                return
        except OSError:
            pass
        webbrowser.open(url)
    threading.Timer(seconds, go).start()


# ---------------------------------------------------------------------------------------------- commands

def cmd_install() -> int:
    print(f"CLIPPILOT {version()} - one-click install and start")
    print("-" * 60)
    for step in (check_python, ensure_ffmpeg, ensure_venv):
        msg = step()
        if msg:
            return fail(msg)
    optional_extras()
    if not ensure_settings(True):
        return fail("Could not write the settings.")
    try:
        pw = first_login()
    except RuntimeError as e:
        return fail(str(e))
    print("\n" + "=" * 60)
    print("  FIRST LOGIN (also saved in LOGIN.txt in this folder)" if pw else "  LOGIN: user name  editor  (password: see LOGIN.txt)")
    login = HERE / "LOGIN.txt"
    if login.is_file():
        for ln in login.read_text(encoding="utf-8").splitlines()[1:3]:
            print("    " + ln)
        stored = next((ln.split(":", 1)[1].strip() for ln in login.read_text(encoding="utf-8").splitlines() if ln.startswith("Password:")), "")
        if stored and to_clipboard(stored):
            print("  The password is copied: in the browser type  editor  and paste it (Ctrl+V).")
    print(f"  Address: {URL}")
    print("  The first visit shows a certificate warning: choose Advanced, then continue.")
    print("=" * 60 + "\n")
    allow_firewall()
    r = clippilot("--network", "--doctor", capture_output=True, text=True, encoding="utf-8", errors="replace")
    print("\n".join((r.stdout or "").splitlines()[-14:]))
    print()
    open_browser_later(URL)
    return cmd_serve(True, prepared=True)


def cmd_serve(network: bool, prepared: bool = False) -> int:
    if not prepared:
        msg = check_python() or ensure_venv()
        if msg:
            return fail(msg)
        if not ensure_settings(network):
            return fail("Could not write the settings.")
        if network and not existing_users():
            print("Nobody can sign in yet. Create the first login.")
            name = input("Name: ").strip()
            if name:
                clippilot("users", "add", name, "--role", "admin", "--config", CFG)
        if network:
            allow_firewall()
    try:
        return clippilot(*(["--network"] if network else [])).returncode
    except KeyboardInterrupt:
        return 0


def cmd_manage() -> int:
    cfg = CFG if (HERE / CFG).is_file() else "newsedit.web.json"
    if not venv_python().exists():
        return fail("Run INSTALL_AND_START first.")
    clippilot("users", "list", "--config", cfg)
    print("\nActions: add  passwd  remove  disable  enable  revoke  unrevoke  offline-list  offline-clear   (blank = quit)")
    while True:
        act = input("action: ").strip()
        if not act:
            return 0
        if act == "offline-list":
            clippilot("users", "offline-list", "--config", cfg)
        else:
            clippilot("users", act, input("name: ").strip(), "--config", cfg)


def remember_learning_folder(folder: str) -> None:
    """V7.2: put the learning folder into the settings file(s) (once), so ClipPilot uses what it learned. Never replaces a folder already set."""
    import json
    files = [HERE / n for n in (CFG, "newsedit.web.json") if (HERE / n).is_file()]
    if not files:
        print(f"\nAdd this line to your settings file so ClipPilot uses what it learned:  \"learning_folder\": {json.dumps(folder)}")
        return
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            print(f"\n{f.name} could not be read; add this line yourself:  \"learning_folder\": {json.dumps(folder)}")
            continue
        if d.get("learning_folder"):
            continue
        d["learning_folder"] = folder
        f.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nSaved learning_folder in {f.name}. Stop and start ClipPilot once so it reads it.")


def cmd_learn_daily() -> int:
    """V7.2: read today's pairs (ClipPilot cut + editor's final) and write SUGGESTIONS.md. Run any time; pairs already read are skipped."""
    if not venv_python().exists():
        return fail("Run INSTALL_AND_START first.")
    print("ClipPilot - daily learning: ClipPilot cut against the editor's final cut")
    print("Put the ClipPilot cut in  <learning folder>\\feedback\\clippilot  and the final in  <learning folder>\\feedback\\final  (same file name).\n")
    folder = input("Learning folder (paste the path): ").strip().strip('"').strip("'")
    if not folder or not Path(folder).is_dir():
        return fail("That folder was not found.")
    r = py("-m", "newsedit_core", "learn", "feedback", folder)
    remember_learning_folder(folder)
    print("\nDone. Open SUGGESTIONS.md in that folder.")
    return r.returncode


def cmd_learn() -> int:
    """V7.2: learn the editing style from a folder of finished videos (can be stopped and run again)."""
    if not venv_python().exists():
        return fail("Run INSTALL_AND_START first.")
    print("ClipPilot - learn the editing style from finished videos")
    print("The learning folder must have a best_videos folder with one sub-folder per story type, holding the best finished videos.")
    print("You can stop with Ctrl+C and run this again: it continues where it stopped.\n")
    folder = input("Learning folder (paste the path): ").strip().strip('"').strip("'")
    if not folder or not Path(folder).is_dir():
        return fail("That folder was not found.")
    r = py("-m", "newsedit_core", "learn", "scan", folder)
    remember_learning_folder(folder)
    print("\nDone. Open PATTERNS.md in that folder." if r.returncode == 0 else "\nStopped. Run this again to continue.")
    return r.returncode


def cmd_create(args: list[str]) -> int:
    msg = check_python() or ensure_venv()
    if msg:
        return fail(msg)
    if not ensure_settings(True):
        return fail("Could not write the settings.")
    out = HERE / "USERS_CREATED.txt"

    def add(name: str, role: str, pw: str) -> None:
        role = role or "editor"
        if role not in ("admin", "editor"):
            print(f"  skipped {name}: role must be admin or editor")
            return
        if user_exists(name):
            print(f"  {name} already exists (left unchanged)")
            return
        pw = pw or genpw()
        if clippilot("users", "add", name, "--role", role, "--password", pw, "--config", CFG, capture_output=True).returncode == 0:
            print(f"  created  {name}  ({role})  password: {pw}")
            with open(out, "a", encoding="utf-8") as f:
                f.write(f"User: {name}   Role: {role}   Password: {pw}\n")
        else:
            print(f"  could not create {name}")

    print("Creating users...")
    if args:
        add(args[0], args[2] if len(args) > 2 else "editor", args[1] if len(args) > 1 else "")
    else:
        f = HERE / "users.txt"
        if not f.is_file():
            return fail("users.txt not found.")
        for line in f.read_text(encoding="utf-8").splitlines():
            parts = [p.strip() for p in line.split(",")]
            if not parts[0] or parts[0].startswith("#"):
                continue
            add(parts[0], parts[1] if len(parts) > 1 else "", parts[2] if len(parts) > 2 else "")
    print(f"\nDone. New passwords are also saved in {out.name}.")
    pause()
    return 0


def main(argv: list[str]) -> int:
    os.chdir(HERE)
    cmd = argv[0] if argv else "install"
    if cmd == "install":
        return cmd_install()
    if cmd == "network":
        return cmd_serve(True)
    if cmd == "local":
        return cmd_serve(False)
    if cmd == "manage-users":
        return cmd_manage()
    if cmd == "learn":
        return cmd_learn()
    if cmd == "learn-daily":
        return cmd_learn_daily()
    if cmd == "create-users":
        return cmd_create(argv[1:])
    print(__doc__)
    return 2


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    sys.exit(main(sys.argv[1:]))
