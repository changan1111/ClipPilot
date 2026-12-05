"""Preflight: is this machine ready to run the pipeline? Every line is pass, warn or fail.

Checks the ffmpeg build (encoders, filters, a real test encode), Python and numpy, folders (writable,
free space), whether the job database can use WAL here, and optionally the clock against an NTP server.
Folders we own (cache, staging, work) are created if missing; the playout folder is never created.
"""
from __future__ import annotations

import socket
import sqlite3
import struct
import sys
import tempfile
import time
import uuid
from pathlib import Path

from .proc import ToolError, run
from .verify import FAIL, PASS, WARN, Check

NEEDED_ENCODERS = ("libx264", "aac")
NEEDED_FILTERS = ("ebur128", "blackdetect", "silencedetect", "astats", "afade", "atrim", "concat", "setpts")
NTP_EPOCH_OFFSET = 2208988800          # seconds between 1900 and 1970


def ok(checks: list[Check]) -> bool:
    return not any(c.status == FAIL for c in checks)


def ntp_offset(server: str, timeout: float = 3.0, port: int = 123) -> float:
    """Seconds the local clock is ahead of the server (negative = behind)."""
    pkt = b"\x1b" + 47 * b"\0"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        t0 = time.time()
        s.sendto(pkt, (server, port))
        data, _ = s.recvfrom(512)
        t1 = time.time()
    if len(data) < 48:
        raise OSError("short reply from time server")
    sec, frac = struct.unpack("!II", data[40:48])
    server_time = sec - NTP_EPOCH_OFFSET + frac / 2 ** 32
    return (t0 + t1) / 2 - server_time


def _tool_lines(args: list[str]) -> str:
    r = run(["ffmpeg", "-hide_banner", *args], 30)
    return r.stdout + r.stderr


def _writable(folder: Path, create: bool) -> str | None:
    """None if a file can be written and removed in `folder`, else the reason."""
    try:
        if not folder.is_dir():
            if not create:
                return "folder does not exist (it is not created automatically)"
            folder.mkdir(parents=True, exist_ok=True)
        probe = folder / f".preflight-{uuid.uuid4().hex[:8]}"
        probe.write_bytes(b"x")
        probe.unlink()
        return None
    except OSError as e:
        return str(e)


def _free_gb(folder: Path) -> float:
    import shutil
    p = folder
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(p).free / 2 ** 30


def preflight(cache=None, staging=None, dest=None, work=None, db=None, min_free_gb: float = 5.0,
              ntp_server: str | None = None, max_clock_error: float = 1.0) -> list[Check]:
    out: list[Check] = []
    add = lambda n, s, d: out.append(Check(n, s, d))

    v = sys.version_info
    add("python", PASS if v >= (3, 11) else FAIL, f"{v.major}.{v.minor}.{v.micro}" + ("" if v >= (3, 11) else ", need 3.11+"))
    try:
        import numpy
        add("numpy", PASS, numpy.__version__)
    except ImportError:
        add("numpy", FAIL, "not installed (pip install numpy)")

    # ffmpeg
    try:
        ver = _tool_lines(["-version"]).splitlines()[0]
        rp = run(["ffprobe", "-version"], 30)
        add("ffmpeg", PASS if rp.returncode == 0 else FAIL, ver if rp.returncode == 0 else "ffprobe is missing or broken")
    except (ToolError, OSError, IndexError) as e:
        add("ffmpeg", FAIL, f"cannot run ffmpeg: {e}")
        return out + [Check("rest", FAIL, "remaining checks need ffmpeg")]
    enc = _tool_lines(["-encoders"])
    miss = [e for e in NEEDED_ENCODERS if f" {e} " not in enc]
    add("encoders", FAIL if miss else PASS, ("missing: " + ", ".join(miss)) if miss else ", ".join(NEEDED_ENCODERS))
    flt = _tool_lines(["-filters"])
    miss = [f for f in NEEDED_FILTERS if f" {f} " not in flt]
    add("filters", FAIL if miss else PASS, ("missing: " + ", ".join(miss)) if miss else "all required filters present")
    hw = [l.strip() for l in _tool_lines(["-hwaccels"]).splitlines()[1:] if l.strip()]
    add("hardware", PASS, ("decode available: " + ", ".join(hw)) if hw else "software only (hardware is not used yet)")

    # a real encode with the house settings, read back
    with tempfile.TemporaryDirectory() as t:
        f = Path(t) / "selftest.mp4"
        try:
            r = run(["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                     "testsrc2=s=320x180:r=25:d=1", "-f", "lavfi", "-i", "sine=f=1000:d=1:sample_rate=48000",
                     "-c:v", "libx264", "-g", "25", "-pix_fmt", "yuv420p", "-c:a", "aac", str(f)], 60)
            d = run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(f), "-f", "null", "-"], 60)
            good = r.returncode == 0 and d.returncode == 0 and not d.stderr.strip()
            add("selftest", PASS if good else FAIL, "encoded and decoded a test clip" if good else (r.stderr or d.stderr).strip()[-200:])
        except ToolError as e:
            add("selftest", FAIL, str(e))

    # folders
    for name, folder, create in (("cache", cache, True), ("staging", staging, True), ("work", work, True),
                                 ("playout", dest, False)):
        if folder is None:
            continue
        folder = Path(folder)
        problem = _writable(folder, create)
        if problem:
            add(name, FAIL, f"{folder}: {problem}")
            continue
        free = _free_gb(folder)
        add(name, PASS if free >= min_free_gb else FAIL,
            f"{folder} writable, {free:.1f} GB free" + ("" if free >= min_free_gb else f" (need {min_free_gb:g})"))

    # job database
    if db is not None:
        dbp = Path(db)
        problem = _writable(dbp.parent, True)
        if problem:
            add("database", FAIL, f"{dbp.parent}: {problem}")
        else:
            try:
                tmp = dbp.parent / f".preflight-{uuid.uuid4().hex[:8]}.db"
                con = sqlite3.connect(tmp)
                mode = con.execute("pragma journal_mode=wal").fetchone()[0]
                con.close()
                for suffix in ("", "-wal", "-shm"):
                    Path(str(tmp) + suffix).unlink(missing_ok=True)
                add("database", PASS if mode == "wal" else FAIL,
                    "SQLite WAL works here" if mode == "wal" else f"SQLite cannot use WAL here (got {mode}); "
                    "put the database on a local disk, not a network share")
            except sqlite3.Error as e:
                add("database", FAIL, str(e))

    # clock
    if ntp_server:
        try:
            off = ntp_offset(ntp_server)
            add("clock", PASS if abs(off) <= max_clock_error else FAIL,
                f"{off:+.2f} s against {ntp_server}" + ("" if abs(off) <= max_clock_error else f" (limit {max_clock_error:g} s)"))
        except OSError as e:
            add("clock", WARN, f"could not reach {ntp_server}: {e}")
    else:
        add("clock", PASS, "not checked (no time server given)")
    return out


def report(checks: list[Check]) -> str:
    lines = [f"Preflight: {'READY' if ok(checks) else 'NOT READY'}", ""]
    lines += [f"  [{c.status.upper():<4}] {c.name:<9} {c.detail}" for c in checks]
    return "\n".join(lines) + "\n"
