"""Per-shot picture checks for Auto Shots: brightness, sharpness and a 64-bit fingerprint, from the proxy.

Same measurement as V3 (analysis.probe_shot): up to 1 s centred in the shot, 3 frames across it; the median brightness and
edge level (so one odd frame, a flash or motion blur, does not condemn a good shot) and the fingerprint of the middle frame.
The raw numbers are cached next to the clip (the verdicts are applied later, so changing the limits needs no re-probe)."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
from pathlib import Path

from .proc import run

_LOCK = threading.Lock()
CACHE_NAME = "shotprobes.json"


def _median(v):
    v = sorted(v)
    return v[len(v) // 2] if v else None


def _cache_load(directory: Path | None) -> dict:
    if directory is None:
        return {}
    try:
        return json.loads((Path(directory) / CACHE_NAME).read_text())
    except (OSError, ValueError):
        return {}


def _cache_put(directory: Path | None, key: str, value) -> None:
    if directory is None:
        return
    with _LOCK:
        data = _cache_load(directory)
        data[key] = value
        target = Path(directory) / CACHE_NAME
        tmp = target.with_suffix(f".tmp-{os.getpid()}-{threading.get_ident()}")
        try:
            tmp.write_text(json.dumps(data))
            os.replace(tmp, target)
        except OSError:
            pass                                             # the cache is a convenience, never an error


def probe_shot(material, s: float, e: float):
    """-> (fingerprint, luma, sharpness); any of them None if the proxy cannot be read."""
    if material.proxy is None:
        return (None, None, None)
    span = max(0.0, e - s)
    win = min(1.0, max(0.2, span - 0.1))
    t0 = max(s, (s + e) / 2 - win / 2)
    key = f"{t0:.2f}|{win:.2f}"
    hit = _cache_load(material.directory).get(key)
    if hit is not None:
        return tuple(hit)
    tmpd = tempfile.mkdtemp(prefix="nep_")
    fl, fe = os.path.join(tmpd, "l.txt"), os.path.join(tmpd, "e.txt")
    out = (None, None, None)
    try:
        graph = (f"fps=3/{win:.3f},split=3[a][b][c];"
                 f"[a]signalstats,metadata=print:file={fl}[o1];"
                 f"[b]edgedetect,signalstats,metadata=print:file={fe}[o2];"
                 f"[c]scale=9:8,format=gray[o3]")
        r = run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "error",
                 "-ss", f"{t0:.2f}", "-t", f"{win:.2f}", "-i", str(material.proxy),
                 "-an", "-sn", "-dn", "-filter_complex", graph,
                 "-map", "[o1]", "-f", "null", "-", "-map", "[o2]", "-f", "null", "-",
                 "-map", "[o3]", "-f", "rawvideo", "pipe:1"], 120, text=False)

        def ys(path):
            try:
                return [float(x) for x in re.findall(r"YAVG=([0-9.]+)", Path(path).read_text())]
            except OSError:
                return []
        luma, sharp = _median(ys(fl)), _median(ys(fe))
        raw, sig = r.stdout or b"", None
        n = len(raw) // 72
        if n >= 1:
            mid = raw[(n // 2) * 72:(n // 2) * 72 + 72]
            bits = 0
            for row in range(8):
                for col in range(8):
                    bits = (bits << 1) | (1 if mid[row * 9 + col] > mid[row * 9 + col + 1] else 0)
            sig = bits
        out = (sig, luma, sharp)
    except Exception:                                        # a failed probe means "unknown", the shot is simply not judged
        out = (None, None, None)
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)
    if any(v is not None for v in out):
        _cache_put(material.directory, key, list(out))
    return out
