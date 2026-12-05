#!/usr/bin/env python3
"""CLIPPILOT launcher. Double-click Mac/START_LOCAL.command (Mac) or Windows\START_LOCAL.bat (Windows), or run:

  python3 NewsEditStrong.py              one editor on this Mac (makes newsedit.web.json the first time, opens the browser)
  python3 NewsEditStrong.py --network    the newsroom server (HTTPS + sign-in; makes newsedit.network.json the first time)
  python3 NewsEditStrong.py --doctor     check this Mac and say what to fix
Anything else is passed to the full command line:  python3 NewsEditStrong.py users list
"""
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):                  # Windows consoles use a legacy code page by default: never stop on a character
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import os  # noqa: E402

os.chdir(HERE)
from newsedit_core.__main__ import main  # noqa: E402

COMMANDS = {"probe", "fingerprint", "conform", "analyze", "sync", "plan", "autocut", "interview", "render", "verify", "deliver", "flush",
            "pending", "fcpxml", "xdcam", "preflight", "submit", "jobs", "worker", "serve", "init", "doctor", "users", "auth"}


def launch(argv: list[str]) -> int:
    if argv and argv[0] in COMMANDS:
        return main(argv)
    flags = set(argv)
    network = "--network" in flags
    cfg = "newsedit.network.json" if network else "newsedit.web.json"
    if "--doctor" in flags:
        if not Path(cfg).is_file():
            return main(["doctor"])
        return main(["doctor", "--config", cfg])
    if not Path(cfg).is_file():
        rc = main(["init", "--config", cfg] + (["--network"] if network else []))
        if rc:
            return rc
        print()
    rest = [a for a in argv if a not in ("--network",)]
    return main(["serve", "--config", cfg] + rest)


if __name__ == "__main__":
    sys.exit(launch(sys.argv[1:]))
