"""Shot size for Auto Shots (V6.3): close-up, medium or wide, measured from how big a FACE is in the middle frame of the shot.

What is measured, and what is not
    One frame from the middle of the shot is read from the proxy (ffmpeg, grayscale, 640 px wide) and looked at with a plain face detector
    (scikit-image's `Cascade`, BSD licence, with the cascade file that ships inside the package). The tallest face found, as a share of
    the frame height, gives the size:
        face height >= 30 % of the frame      "close"   (close-up)
        face height 12 % to 30 %              "medium"  (medium shot)
        face found, smaller than 12 %         "wide"    (wide shot with people)
        no face found                         None      (NOT MEASURED: it could be a wide, a detail, a building or a fire; nothing is claimed)
    So only shots with a visible, roughly front-facing face get a size. Everything else stays neutral: no reward, no penalty, and no reason
    ever mentions a size for it. No neural network, no network access, no model download.

If scikit-image is not installed, `available()` is False and the editorial layer simply skips shot-size variety (the cut is then exactly
what V6.2 would have made). The raw measurement is cached next to the clip in `shotsize.json`.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import tempfile
import threading
from pathlib import Path

from .proc import run

_LOCK = threading.Lock()
CACHE_NAME = "shotsize.json"
FRAME_W = 640
CLOSE_RATIO = 0.30
MEDIUM_RATIO = 0.12
MIN_FACE_PX = 24                      # smallest face the detector looks for, at 640 px wide
LABELS = {"close": "close-up", "medium": "medium shot", "wide": "wide shot"}

_detector = None
_detector_lock = threading.Lock()


def available() -> bool:
    return importlib.util.find_spec("skimage") is not None


def why_unavailable() -> str:
    return "" if available() else "shot-size variety needs scikit-image (pip install -r requirements-vision.txt); it is skipped for now"


def classify(face_height_ratio: float | None) -> str | None:
    """The size class for the tallest face's share of the frame height; None for no face."""
    if face_height_ratio is None:
        return None
    if face_height_ratio >= CLOSE_RATIO:
        return "close"
    if face_height_ratio >= MEDIUM_RATIO:
        return "medium"
    return "wide"


def _get_detector():
    global _detector
    with _detector_lock:
        if _detector is None:
            from skimage import data
            from skimage.feature import Cascade
            _detector = Cascade(data.lbp_frontal_face_cascade_filename())
        return _detector


def tallest_face_ratio(gray, detect=None) -> float | None:
    """`gray` = 2-D uint8 array (rows, columns). -> the tallest face's height / frame height, or None when no face is found.
    `detect(gray) -> [height_px, ...]` is replaceable for tests."""
    h = int(gray.shape[0])
    if detect is None:
        def detect(img):
            try:
                found = _get_detector().detect_multi_scale(img=img, scale_factor=1.2, step_ratio=1, min_size=(MIN_FACE_PX, MIN_FACE_PX),
                                                           max_size=(img.shape[1], img.shape[0]))
            except Exception:                                      # noqa: BLE001 - a detector that fails means "not measured"
                return []
            return [int(f["height"]) for f in found]
    heights = [x for x in detect(gray) if x > 0]
    return (max(heights) / h) if heights else None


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
            pass                                                   # the cache is a convenience, never an error


def probe_size(material, s: float, e: float, detect=None):
    """-> (size class or None, face height ratio or None) for the middle of the shot. (None, None) = not measured."""
    if material.proxy is None or not available():
        return (None, None)
    mid = (s + e) / 2
    key = f"{mid:.2f}"
    hit = _load(material.directory).get(key)
    if hit is not None:
        ratio = None if hit == "none" else float(hit)
        return (classify(ratio), ratio)
    import numpy as np
    tmpd = tempfile.mkdtemp(prefix="nep_s_")
    ratio, ok = None, False
    try:
        r = run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "error", "-ss", f"{mid:.2f}", "-i", str(material.proxy),
                 "-an", "-sn", "-dn", "-frames:v", "1", "-vf", f"scale={FRAME_W}:-2,format=gray", "-f", "rawvideo", "pipe:1"], 120, text=False)
        raw = r.stdout or b""
        if len(raw) >= FRAME_W * 16 and len(raw) % FRAME_W == 0:
            gray = np.frombuffer(raw, dtype=np.uint8).reshape(-1, FRAME_W)
            ratio = tallest_face_ratio(gray, detect)
            ok = True
    except Exception:                                              # noqa: BLE001 - "not measured" is an answer, not an error
        ok = False
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)
    if not ok:
        return (None, None)                                        # a failed read is not cached: it may work next time
    _put(material.directory, key, "none" if ratio is None else round(ratio, 4))
    return (classify(ratio), ratio)
