"""Per-shot motion measurement for the V6 editorial layer: how much the picture changes from frame to frame.

One ffmpeg pass over up to 2 s centred in the shot, 5 frames a second at 160 px wide, `signalstats` YDIF (the mean change in
brightness between one frame and the next, 0-255 scale). About 0.05-0.3 s per shot on a proxy. Roughly: below 0.8 the picture is
effectively still (a locked-off camera on a static scene), around 4 or more there is clear movement.
Cached next to the clip in `shotmotion.json`. If the proxy cannot be read the answer is None ("not measured") and nothing that
depends on motion is claimed. No model, no network.
"""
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
CACHE_NAME = "shotmotion.json"


def _load(directory: Path | None) -> dict:
    if directory is None:
        return {}
    try:
        return json.loads((Path(directory) / CACHE_NAME).read_text())
    except (OSError, ValueError):
        return {}


def _put(directory: Path | None, key: str, value) -> None:
    if directory is None:
        return
    with _LOCK:
        data = _load(directory)
        data[key] = value
        target = Path(directory) / CACHE_NAME
        tmp = target.with_suffix(f".tmp-{os.getpid()}-{threading.get_ident()}")
        try:
            tmp.write_text(json.dumps(data))
            os.replace(tmp, target)
        except OSError:
            pass                                             # the cache is a convenience, never an error


def probe_motion(material, s: float, e: float) -> float | None:
    """-> mean frame-to-frame brightness change (YDIF) over the shot's middle, or None if it cannot be measured."""
    if material.proxy is None:
        return None
    span = max(0.0, e - s)
    win = min(2.0, max(0.4, span - 0.1))
    t0 = max(s, (s + e) / 2 - win / 2)
    key = f"{t0:.2f}|{win:.2f}"
    hit = _load(material.directory).get(key)
    if hit is not None:
        return None if hit == "none" else float(hit)
    tmpd = tempfile.mkdtemp(prefix="nep_m_")
    path = os.path.join(tmpd, "m.txt")
    value = None
    try:
        run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "error",
             "-ss", f"{t0:.2f}", "-t", f"{win:.2f}", "-i", str(material.proxy), "-an", "-sn", "-dn",
             "-vf", "fps=5,scale=160:-2,signalstats,metadata=print:file=" + path, "-f", "null", "-"], 120, text=False)
        vals = [float(x) for x in re.findall(r"YDIF=([0-9.]+)", Path(path).read_text())]
        vals = vals[1:]                                      # the first frame has nothing to be compared with
        if vals:
            value = sum(vals) / len(vals)
    except Exception:                                        # noqa: BLE001 - "not measured" is an answer, not an error
        value = None
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)
    _put(material.directory, key, "none" if value is None else round(value, 4))
    return value
