"""V6.6: is this one event filmed by several cameras? Decided from the SOUND, not from the clip lengths.

Several cameras at the same interview, panel or debate hear the same voices, so their sound lines up when one is shifted against the
other (the same GCC-PHAT match the interview step uses to sync them). A short stretch of sound (up to 60 s, two stretches when the
clips are long) is read from each clip at 8 kHz and matched to the first clip's. If EVERY other clip matches with confidence, the clips
are one event: `verdict` is "audio". If the sound cannot be read or does not match, `verdict` is None and the caller may still guess
from the lengths (presets.py), but must say that it is only a guess.

Limits, stated plainly: microphones that are fully isolated (each person on their own lapel mic, no sound leaking between them) may
not match each other, and cameras that started more than 30 s apart are not found. Both give None, never a wrong "audio".
"""
from __future__ import annotations

import re
import subprocess

import numpy as np

from .sync import CONFIDENT_RATIO, SyncError, gcc_phat

RATE = 8000
WINDOW_S = 60.0
MAX_LAG_S = 30.0
MIN_SAMPLES = 10 * RATE


def read_audio(path, start: float = 0.0, seconds: float = WINDOW_S, timeout: float = 60.0):
    """Mono 8 kHz samples of a stretch of a clip's sound as floats, or None when it has none or cannot be read."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.2f}", "-t", f"{seconds:.2f}", "-i", str(path), "-vn", "-ac", "1",
           "-ar", str(RATE), "-f", "s16le", "-"]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=timeout, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    if len(out) < 2 * MIN_SAMPLES:
        return None
    return np.frombuffer(out[: len(out) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0


def _windows(durations) -> list[float]:
    known = [d for d in durations if isinstance(d, (int, float)) and d > 0]
    starts = [0.0]
    if known and min(known) >= 150:
        starts.append(60.0)                    # a second stretch, in case the first one is before anyone speaks
    return starts


def looks_multicam(paths, durations=None, reader=read_audio) -> dict:
    """-> {"verdict": "audio" or None, "ratios": {name: best match ratio or None}, "checked": clips whose sound could be matched}.
    `reader(path, start)` is replaceable for tests."""
    paths = [str(p) for p in paths]
    durations = list(durations) if durations is not None else [None] * len(paths)
    res = {"verdict": None, "ratios": {}, "checked": 0}
    if len(paths) < 2 or len(paths) > 8:
        return res
    starts = _windows(durations)
    ref = {s: reader(paths[0], s) for s in starts}
    for p in paths[1:]:
        best = None
        for s in starts:
            a, b = ref.get(s), reader(p, s)
            if a is None or b is None:
                continue
            try:
                r = gcc_phat(a, b, RATE, MAX_LAG_S).ratio
            except SyncError:                   # a silent stretch: nothing to match
                continue
            best = r if best is None else max(best, r)
        res["ratios"][re.split(r"[\\/]", p)[-1]] = None if best is None else round(float(best), 2)
    got = [v for v in res["ratios"].values() if v is not None]
    res["checked"] = len(got)
    if got and len(got) == len(paths) - 1 and all(v >= CONFIDENT_RATIO for v in got):
        res["verdict"] = "audio"
    return res
