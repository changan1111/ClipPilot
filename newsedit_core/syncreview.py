"""Sync review: everything an editor needs to confirm (or correct) an automatic sync.

`review()` measures the offset between a picture clip's own sound (the reference) and a separate sound clip
(the target) and returns plain JSON data: the best offset, its confidence, the competing candidates, and
waveform overviews of both clips. `window_peaks()` gives a finer waveform for any stretch, for zooming in.

Convention (same as sync.py): lag > 0 means the sound clip's content happens LATER than the picture clip's.
Programme time t takes its sound from sound-clip time t + lag, so lag becomes `audio_shift_samples` in the edit list.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .config import ProjectConfig
from .sync import SyncError, gcc_phat, read_wav_mono
from .timebase import FrameRate

OVERVIEW_BUCKETS = 3000
MAX_SYNC_SECONDS = 900.0          # longer clips are refused: the correlation needs memory in proportion to length
MAX_LAG_SECONDS = 120.0
MIN_OVERLAP_SECONDS = 1.0


def peaks(x: np.ndarray, rate: int, start_s: float, dur_s: float, n: int) -> list[list[int]]:
    """[min, max] pairs (-100..100, percent of full scale) for n equal slices of [start_s, start_s + dur_s)."""
    if n < 1 or dur_s <= 0:
        return []
    edges = np.round((start_s + dur_s * np.arange(n + 1) / n) * rate).astype(np.int64)
    out = []
    for a, b in zip(edges[:-1], edges[1:]):
        a2, b2 = max(a, 0), min(max(b, a + 1), len(x))
        if a2 >= b2:
            out.append([0, 0])
            continue
        seg = x[a2:b2]
        out.append([int(round(float(seg.min()) * 100)), int(round(float(seg.max()) * 100))])
    return out


def window_peaks(wav_path, start_s: float, dur_s: float, n: int = 800) -> dict:
    """A closer look at one stretch of one clip's sync audio."""
    if not (0 < dur_s <= 600) or not (10 <= n <= 4000) or not math.isfinite(start_s):
        raise SyncError("bad waveform window")
    x, rate = read_wav_mono(wav_path)
    return {"start": start_s, "dur": dur_s, "peaks": peaks(x, rate, start_s, dur_s, n)}


def lag_to_shift_samples(lag_seconds: float, sample_rate: int = 48000) -> int:
    return int(round(lag_seconds * sample_rate))


def _loudest(x: np.ndarray, rate: int, lo: float, hi: float, span: float = 2.0) -> float:
    """Centre of the loudest `span` seconds inside [lo, hi] (where a match is easiest to see)."""
    step = int(span * rate)
    a, b = max(int(lo * rate), 0), min(int(hi * rate), len(x))
    if b - a <= step:
        return (lo + hi) / 2
    best, best_i = -1.0, a
    for i in range(a, b - step + 1, max(step // 2, 1)):
        e = float(np.mean(x[i:i + step] ** 2))
        if e > best:
            best, best_i = e, i
    return (best_i + step / 2) / rate


def review(reference, target, cfg: ProjectConfig | None = None, max_lag_s: float = MAX_LAG_SECONDS) -> dict:
    """`reference` and `target` are ConformResult objects. Returns JSON-safe data (see module docstring)."""
    cfg = cfg or ProjectConfig()
    ref, r1 = read_wav_mono(reference.sync_audio)
    tgt, r2 = read_wav_mono(target.sync_audio)
    if r1 != r2:
        raise SyncError(f"sample rates differ ({r1} vs {r2}); conform both clips first")
    dur_r, dur_t = len(ref) / r1, len(tgt) / r1
    if max(dur_r, dur_t) > MAX_SYNC_SECONDS:
        raise SyncError(f"clips longer than {MAX_SYNC_SECONDS / 60:.0f} minutes cannot be synced automatically")
    fr = FrameRate(cfg.fps)
    res = gcc_phat(ref, tgt, r1, max_lag_s, fr)

    lag = res.lag_seconds
    lo, hi = max(0.0, -lag), min(dur_r, dur_t - lag)              # picture-clip time that both clips cover
    overlap = max(0.0, hi - lo)
    note = ""
    if overlap < MIN_OVERLAP_SECONDS:
        note = "the clips barely overlap at this offset"
    elif overlap < dur_r - 0.5:
        note = f"the sound clip covers only {overlap:.1f} s of the {dur_r:.1f} s picture clip at this offset"
    focus = _loudest(ref, r1, lo, hi) if overlap >= MIN_OVERLAP_SECONDS else dur_r / 2
    ratio = None if res.ratio == float("inf") else round(res.ratio, 2)
    return {
        "confident": bool(res.confident), "needs_review": bool(res.needs_review), "ratio": ratio,
        "lag_seconds": round(lag, 6), "lag_ms": round(lag * 1000, 1), "lag_frames": int(res.lag_frames),
        "off_grid_ms": round(res.off_grid_ms, 2),
        "candidates": [{"lag_seconds": round(c.lag_seconds, 6), "lag_ms": round(c.lag_seconds * 1000, 1),
                        "lag_frames": fr.seconds_to_frames(c.lag_seconds), "strength": round(c.strength, 4)}
                       for c in res.candidates],
        "reference_seconds": round(dur_r, 3), "target_seconds": round(dur_t, 3),
        "overlap": [round(lo, 3), round(hi, 3)], "coverage_note": note, "focus": round(focus, 3),
        "fps": f"{cfg.fps.numerator}/{cfg.fps.denominator}", "shift_sample_rate": cfg.audio_rate,
        "overview": {"reference": peaks(ref, r1, 0.0, dur_r, OVERVIEW_BUCKETS),
                     "target": peaks(tgt, r1, 0.0, dur_t, OVERVIEW_BUCKETS)},
    }
