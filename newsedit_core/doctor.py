"""`doctor`: is this machine ready, and if not, what exactly to type. V3's friendly check on top of Core's preflight.

Core's preflight answers "can the pipeline run" (ffmpeg build, a real encode, folders, WAL database, clock). The doctor adds what
a newsroom set-up trips over: the MPEG-2 / MXF encoder the playout format needs (proved with a real one-second XDCAM encode),
openssl for HTTPS, whether anybody can sign in, the folders named in the settings file, and a FIX line for every problem.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

from . import __version__
from .proc import ToolError, run
from .verify import FAIL, PASS, WARN

FIXES = {
    "python": "Install Python 3.11 or newer (macOS: brew install python; Windows: winget install Python.Python.3.12).",
    "numpy": "Run: python3 -m pip install -r requirements.txt",
    "ffmpeg": "Run: brew install ffmpeg (Windows: winget install Gyan.FFmpeg, then open a new window)",
    "encoders": "Reinstall ffmpeg: brew reinstall ffmpeg",
    "filters": "Reinstall ffmpeg: brew reinstall ffmpeg",
    "selftest": "Reinstall ffmpeg: brew reinstall ffmpeg",
    "database": "Put the data folder on this computer's own disk, not on a network share.",
    "cache": "Choose a folder you can write to (\"cache\" in the settings file) with free space.",
    "staging": "Choose a folder you can write to (\"staging\" in the settings file) with free space.",
    "work": "Choose a folder you can write to (\"work\" in the settings file) with free space.",
    "playout": "Mount the playout share first (the folder is never created automatically), or correct \"dest\" in the settings file.",
    "clock": "Fix the computer's clock (Mac: System Settings > General > Date & Time; Windows: Settings > Time & language > set time automatically).",
}


def xdcam_selftest() -> tuple[str, str]:
    """A real one-second XDCAM HD422 MXF encode with the house audio layout, read back with ffprobe."""
    with tempfile.TemporaryDirectory() as t:
        out = Path(t) / "selftest.mxf"
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=25:d=1",
               "-f", "lavfi", "-i", "sine=f=1000:d=1:sample_rate=48000", "-map", "0:v", "-c:v", "mpeg2video", "-pix_fmt", "yuv422p",
               "-b:v", "50M", "-minrate", "50M", "-maxrate", "50M", "-bufsize", "36M", "-g", "12", "-bf", "2",
               "-vf", "setfield=tff", "-flags", "+ildct+ilme", "-map", "1:a", "-c:a", "pcm_s24le", "-ar", "48000", "-f", "mxf", str(out)]
        try:
            r = run(cmd, 120)
        except ToolError as e:
            return FAIL, str(e)
        if r.returncode != 0 or not out.exists():
            return FAIL, (r.stderr or "encode failed").strip()[-200:]
        p = run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,profile,width,height", "-of", "csv=p=0", str(out)], 30)
        return (PASS, "encoded a 1 s XDCAM HD422 MXF test clip") if "mpeg2video" in p.stdout else (FAIL, p.stdout.strip() or "unreadable")


def checks(cfg=None, ntp: str | None = None) -> list[tuple[str, str, str]]:
    """-> [(name, status, detail)]. `cfg` is a WebConfig (or None for the machine-only checks)."""
    from .preflight import preflight
    from .web import LOOPBACK
    out: list[tuple[str, str, str]] = []
    base = Path(".")
    pf = preflight(cache=cfg.cache if cfg else None, staging=cfg.staging if cfg else None, dest=(cfg.dest or None) if cfg else None,
                   work=cfg.work if cfg else None, db=cfg.db if cfg else None, ntp_server=ntp)
    out += [(c.name, c.status, c.detail) for c in pf]
    st, detail = xdcam_selftest() if not any(c.name == "ffmpeg" and c.status == FAIL for c in pf) else (WARN, "skipped (no ffmpeg)")
    out.append(("xdcam", st, detail))
    ossl = shutil.which("openssl")
    try:
        import cryptography                                       # noqa: F401 - the certificate can also be made without the openssl program
        crypto = True
    except ImportError:
        crypto = False
    out.append(("openssl", PASS if (ossl or crypto) else WARN,
                ossl or ("not found, using the cryptography package" if crypto else
                         "not found: the certificate for \"https\": true needs openssl (ships with macOS) or: python -m pip install cryptography")))
    from . import words as speech                     # optional: light local speech timing for doubtful interview cuts
    try:
        if speech.available():
            out.append(("speech", PASS, f"speech timing ready (model {speech.model_name()}, local, no account)"))
        else:
            out.append(("speech", WARN, f"optional, not ready: {speech.why_unavailable()}. Run Mac/INSTALL_AND_START.command to add it"))
    except Exception as e:                            # noqa: BLE001 - an optional extra never fails the check
        out.append(("speech", WARN, f"optional, could not be checked ({e})"))
    from . import shotsize                            # optional: shot-size variety for Auto Shots
    out.append(("shot size", PASS if shotsize.available() else WARN,
                "shot-size variety ready (scikit-image, local)" if shotsize.available() else f"optional, not ready: {shotsize.why_unavailable()}"))
    if cfg is not None:
        from .auth import Auth
        try:
            auth = Auth(cfg.db)
            configured = auth.login_configured()
            mode = "none needed (local_open)" if cfg.local_open else auth.describe_mode()
            net = cfg.host not in LOOPBACK
            bad = (not configured and not cfg.local_open) or (net and not configured)
            out.append(("login", FAIL if bad else PASS, mode + ("  (network mode needs one)" if bad and net else "")))
        except Exception as e:                                   # a damaged database is a finding, not a crash
            out.append(("login", FAIL, f"cannot read the login database: {e}"))
        if cfg.host not in LOOPBACK:
            ok = cfg.https or cfg.behind_proxy
            out.append(("https", PASS if ok else FAIL, "HTTPS on" if cfg.https else "behind a TLS proxy" if cfg.behind_proxy
                        else "network mode without HTTPS: passwords would cross the LAN in clear text"))
        if cfg.stage_dir:
            p = Path(cfg.stage_dir)
            ok = p.is_dir() and os.access(p, os.W_OK)
            out.append(("stage", PASS if ok else FAIL, f"{p}" + ("" if ok else " is missing or not writable")))
        if not cfg.media_roots:
            out.append(("media", FAIL, "no media folders in the settings file, so no clip can be chosen"))
        else:
            gone = [r for r in cfg.media_roots if not Path(r).is_dir()]
            out.append(("media", WARN if gone else PASS, ("missing: " + ", ".join(gone)) if gone else f"{len(cfg.media_roots)} media folder(s) found"))
    return out


def report(rows) -> str:
    lines = ["", f"CLIPPILOT {__version__} - system check", "-" * 64]
    bad = 0
    for name, status, detail in rows:
        tag = {"pass": "OK ", "warn": "WARN", "fail": "FIX "}.get(status, status.upper())
        lines.append(f"[{tag}] {name:<10} {detail}")
        if status == FAIL:
            bad += 1
            if name in FIXES:
                lines.append(f"       -> {FIXES[name]}")
    lines += ["-" * 64, "All good." if not bad else f"{bad} item(s) need attention.", ""]
    return "\n".join(lines)


def run_doctor(cfg=None, ntp: str | None = None) -> int:
    rows = checks(cfg, ntp)
    print(report(rows))
    return 0 if not any(s == FAIL for _, s, _ in rows) else 1
