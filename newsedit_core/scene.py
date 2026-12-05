"""V6.6: what do the PICTURES say about a set of clips? How many people are in view, and which camera is the wide shot.

A few frames (up to 6, spread across the clip) are read from each clip and looked at with the same plain face detector that Auto Shots
uses for shot size (scikit-image's `Cascade`; no neural network, no model download, no network). From the number of faces per frame:
    - the clip where several faces are seen together, while every other clip shows one face at most, is the WIDE camera;
    - the number of people is the most faces seen in one frame of the wide camera, or the number of cameras that show a face.
It is a hint, never a decision: it fills in the camera roles on the screen (which the person can change) and the wording of the note.

Limits, plainly: the detector finds faces that look roughly at the camera. Profiles, masks, hats pulled down, small faces and dark
pictures are missed, so a person can be missed but a face is not invented. Nothing is claimed when no face is found. Without
scikit-image `available()` is False and this step is skipped.
"""
from __future__ import annotations

import subprocess

import numpy as np

from . import shotsize

FRAME_W = 640
SAMPLES = 6
MIN_FACE_PX_SHARE = 0.04            # a "face" smaller than this share of the frame height is too small to count as a person in view


def available() -> bool:
    return shotsize.available()


def grab_gray(path, t: float, timeout: float = 30.0):
    """One grayscale frame (rows, cols) uint8 at second `t`, or None when it cannot be read."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1",
           "-vf", f"scale={FRAME_W}:-2,format=gray", "-f", "rawvideo", "-"]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=timeout, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    if not out or len(out) % FRAME_W:
        return None
    return np.frombuffer(out, dtype=np.uint8).reshape(-1, FRAME_W)


def face_heights(gray) -> list[int]:
    """Heights in pixels of every face found in the frame."""
    try:
        found = shotsize._get_detector().detect_multi_scale(img=gray, scale_factor=1.2, step_ratio=1,
                                                            min_size=(shotsize.MIN_FACE_PX, shotsize.MIN_FACE_PX),
                                                            max_size=(gray.shape[1], gray.shape[0]))
    except Exception:                                           # noqa: BLE001 - a detector that fails means "not measured"
        return []
    return [int(f["height"]) for f in found]


def look_at_clip(path, duration, grab=grab_gray, detect=face_heights) -> dict:
    """-> {"faces": [faces counted in each sampled frame], "max": most faces in one frame, "median": median count, "ratio": the median
    tallest face's share of the frame height (None when no face was found)}."""
    d = float(duration) if isinstance(duration, (int, float)) and duration > 0 else 10.0
    times = [d * (0.1 + 0.8 * k / (SAMPLES - 1)) for k in range(SAMPLES)]
    counts, tallest = [], []
    for t in times:
        g = grab(path, t)
        if g is None:
            continue
        hs = [h for h in detect(g) if h / g.shape[0] >= MIN_FACE_PX_SHARE]
        counts.append(len(hs))
        if hs:
            tallest.append(max(hs) / g.shape[0])
    if not counts:
        return {"faces": [], "max": 0, "median": 0, "ratio": None}
    return {"faces": counts, "max": max(counts), "median": int(np.median(counts)),
            "ratio": round(float(np.median(tallest)), 3) if tallest else None}


def describe(paths, durations, grab=grab_gray, detect=face_heights) -> dict:
    """-> {"looks": [per-clip look], "wide": index of the wide camera or None, "people": count or None}."""
    looks = [look_at_clip(p, d, grab, detect) for p, d in zip(paths, durations)]
    out = {"looks": looks, "wide": None, "people": None}
    if not any(lk["max"] > 0 for lk in looks):
        return out
    several = [i for i, lk in enumerate(looks) if lk["median"] >= 2]
    singles_only = all(lk["median"] <= 1 for i, lk in enumerate(looks) if i not in several)
    if len(several) == 1 and singles_only and len(looks) >= 3:           # with 2 clips one cannot tell "wide + one close" from "two people"
        out["wide"] = several[0]
        out["people"] = max(looks[several[0]]["max"], sum(1 for i, lk in enumerate(looks) if i != several[0] and lk["max"] >= 1))
    else:
        out["people"] = max(max(lk["max"] for lk in looks), sum(1 for lk in looks if lk["median"] >= 1))
    return out
