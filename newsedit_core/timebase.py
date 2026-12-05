"""Exact time math. Everything is a Fraction; floats are never used for cuts.

Rule for the whole project: nothing outside this module converts between
seconds and frames or formats timecode.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

_ALIASES = {
    "23.976": Fraction(24000, 1001),
    "29.97": Fraction(30000, 1001),
    "59.94": Fraction(60000, 1001),
    "119.88": Fraction(120000, 1001),
}


def to_fraction(value) -> Fraction:
    """Convert int, Fraction, str or float to an exact Fraction.

    Floats go through their shortest decimal text, so 0.04 means exactly 4/100.
    """
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value)
    return Fraction(str(value).strip())


def parse_rate(value) -> Fraction:
    """Parse a frame rate such as 25, '25/1', '30000/1001' or '29.97'."""
    if isinstance(value, (int, Fraction)):
        rate = Fraction(value)
    else:
        text = str(value).strip()
        if text in _ALIASES:
            rate = _ALIASES[text]
        else:
            try:
                rate = Fraction(text)
            except (ValueError, ZeroDivisionError):
                raise ValueError(f"not a valid frame rate: {value!r}") from None
    if rate <= 0:
        raise ValueError(f"frame rate must be positive: {value!r}")
    return rate


@dataclass(frozen=True)
class FrameRate:
    fps: Fraction

    @classmethod
    def parse(cls, value) -> "FrameRate":
        return cls(parse_rate(value))

    # --- basic conversions -------------------------------------------------
    @property
    def frame_duration(self) -> Fraction:
        return 1 / self.fps

    @property
    def nominal(self) -> int:
        """Integer frames-per-second used for timecode counting (30 for 29.97)."""
        return math.floor(self.fps + Fraction(1, 2))

    def frames_to_seconds(self, frames: int) -> Fraction:
        return Fraction(frames) / self.fps

    def seconds_to_frames(self, seconds, mode: str = "round") -> int:
        x = to_fraction(seconds) * self.fps
        if mode == "round":
            return math.floor(x + Fraction(1, 2))  # half up
        if mode == "floor":
            return math.floor(x)
        if mode == "ceil":
            return math.ceil(x)
        raise ValueError(f"unknown mode: {mode!r}")

    def frames_to_samples(self, frames: int, sample_rate: int) -> int:
        """Audio sample position of a frame boundary (half up).

        Always computed from the absolute frame number, so rounding never
        accumulates, even at 29.97 where a frame is not a whole number of samples.
        """
        return math.floor(Fraction(frames) * sample_rate / self.fps + Fraction(1, 2))

    def snap(self, seconds, mode: str = "round") -> Fraction:
        """Move a time onto the frame grid."""
        return self.frames_to_seconds(self.seconds_to_frames(seconds, mode))

    # --- timecode ----------------------------------------------------------
    @property
    def drop_capable(self) -> bool:
        return self.fps in (Fraction(30000, 1001), Fraction(60000, 1001))

    @property
    def _drop(self) -> int:
        return self.nominal // 15  # 2 for 29.97, 4 for 59.94

    def format_timecode(self, frames: int, drop_frame: bool | None = None) -> str:
        if frames < 0:
            raise ValueError("negative frame counts are not supported")
        if drop_frame is None:
            drop_frame = self.drop_capable
        if drop_frame and not self.drop_capable:
            raise ValueError(f"{float(self.fps):.3f} fps has no drop-frame timecode")
        n, d = self.nominal, self._drop
        if drop_frame:
            per_min = n * 60 - d
            per_10min = per_min * 10 + d
            tens, rem = divmod(frames, per_10min)
            frames += d * 9 * tens
            if rem >= d:
                frames += d * ((rem - d) // per_min)
        ff = frames % n
        ss = (frames // n) % 60
        mm = (frames // (n * 60)) % 60
        hh = frames // (n * 3600)
        sep = ";" if drop_frame else ":"
        return f"{hh:02d}:{mm:02d}:{ss:02d}{sep}{ff:02d}"

    def parse_timecode(self, text: str) -> int:
        t = text.strip()
        drop_frame = ";" in t
        parts = t.replace(";", ":").split(":")
        if len(parts) != 4 or not all(p.isdigit() for p in parts):
            raise ValueError(f"bad timecode: {text!r}")
        hh, mm, ss, ff = (int(p) for p in parts)
        n, d = self.nominal, self._drop
        if ff >= n or ss >= 60 or mm >= 60:
            raise ValueError(f"timecode field out of range: {text!r}")
        if drop_frame:
            if not self.drop_capable:
                raise ValueError(f"{float(self.fps):.3f} fps has no drop-frame timecode")
            if ss == 0 and mm % 10 != 0 and ff < d:
                raise ValueError(f"dropped timecode does not exist: {text!r}")
        total = (hh * 3600 + mm * 60 + ss) * n + ff
        if drop_frame:
            minutes = hh * 60 + mm
            total -= d * (minutes - minutes // 10)
        return total
