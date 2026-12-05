"""Audio sync by GCC-PHAT cross-correlation, with a confidence score.

lag > 0 means the target's content happens LATER than the reference's.
To line them up, shift the target earlier by `lag`.

Confidence = main peak divided by the strongest competing peak elsewhere.
Repeating sounds (a metronome, a looped bed) give a ratio near 1 and are
flagged for an editor instead of being trusted.
"""
from __future__ import annotations

import wave
from dataclasses import dataclass, field
from fractions import Fraction

import numpy as np

from .timebase import FrameRate

CONFIDENT_RATIO = 3.0     # starting value; calibrate on real footage
MIN_RMS = 1e-4            # below this the audio is treated as silent


class SyncError(RuntimeError):
    pass


@dataclass
class Candidate:
    lag_seconds: float
    strength: float


@dataclass
class SyncResult:
    lag_seconds: float
    lag_frames: int
    off_grid_ms: float          # distance of the true lag from the nearest frame
    peak: float
    second_peak: float
    ratio: float
    confident: bool
    candidates: list[Candidate] = field(default_factory=list)

    @property
    def needs_review(self) -> bool:
        return not self.confident


def read_wav_mono(path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise SyncError("expected 16-bit WAV")
        rate, ch = w.getframerate(), w.getnchannels()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    return data, rate


def _prepare(x: np.ndarray, name: str) -> np.ndarray:
    x = x.astype(np.float64)
    x -= x.mean()
    rms = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
    if rms < MIN_RMS:
        raise SyncError(f"{name} audio is silent, so sync cannot be measured")
    return x


def _peaks(cc: np.ndarray, count: int, exclude: int) -> list[tuple[int, float]]:
    work = cc.copy()
    out = []
    for _ in range(count):
        i = int(np.argmax(work))
        if work[i] <= 0:
            break
        out.append((i, float(cc[i])))
        work[max(0, i - exclude): i + exclude + 1] = -np.inf
    return out


def gcc_phat(ref: np.ndarray, sig: np.ndarray, fs: int, max_lag_s: float | None = None,
             frame_rate: FrameRate | None = None) -> SyncResult:
    ref, sig = _prepare(ref, "reference"), _prepare(sig, "target")
    n = len(ref) + len(sig)
    nfft = 1 << (n - 1).bit_length()
    spec = np.fft.rfft(sig, nfft) * np.conj(np.fft.rfft(ref, nfft))
    spec /= np.abs(spec) + 1e-12                      # PHAT whitening
    cc = np.fft.irfft(spec, nfft)

    limit = max(len(ref), len(sig)) - 1
    if max_lag_s is not None:
        limit = min(limit, int(max_lag_s * fs))
    limit = max(1, min(limit, nfft // 2 - 1))
    cc = np.concatenate((cc[-limit:], cc[:limit + 1]))   # index i  ->  lag i - limit

    exclude = max(2, int(0.02 * fs))                   # 20 ms around a peak is the same peak
    found = _peaks(cc, 3, exclude)
    if not found:
        raise SyncError("no correlation peak found")
    idx, peak = found[0]
    second = found[1][1] if len(found) > 1 else 0.0

    offset = 0.0                                       # sub-sample refinement
    if 0 < idx < len(cc) - 1:
        y0, y1, y2 = cc[idx - 1], cc[idx], cc[idx + 1]
        denom = y0 - 2 * y1 + y2
        if denom != 0:
            offset = float(np.clip(0.5 * (y0 - y2) / denom, -0.5, 0.5))
    lag_s = (idx - limit + offset) / fs

    fr = frame_rate or FrameRate.parse(25)
    frames = fr.seconds_to_frames(lag_s)
    off_grid = (lag_s - float(fr.frames_to_seconds(frames))) * 1000
    ratio = peak / second if second > 1e-12 else float("inf")
    cands = [Candidate((i - limit) / fs, v) for i, v in found]
    return SyncResult(lag_s, frames, off_grid, peak, second, ratio, ratio >= CONFIDENT_RATIO, cands)


def sync_wavs(reference_wav, target_wav, max_lag_s: float | None = 30.0,
              frame_rate: FrameRate | None = None) -> SyncResult:
    ref, r1 = read_wav_mono(reference_wav)
    sig, r2 = read_wav_mono(target_wav)
    if r1 != r2:
        raise SyncError(f"sample rates differ ({r1} vs {r2}); conform both clips first")
    return gcc_phat(ref, sig, r1, max_lag_s, frame_rate)


def sync_clips(reference, target, max_lag_s: float | None = 30.0,
               frame_rate: FrameRate | None = None) -> SyncResult:
    """Sync two ConformResult objects using their 8 kHz sync audio."""
    return sync_wavs(reference.sync_audio, target.sync_audio, max_lag_s, frame_rate)
