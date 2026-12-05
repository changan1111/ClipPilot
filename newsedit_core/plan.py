"""The edit list (EDL): the single source of truth for what goes on air.

Ranges are [in, out): `in` is the first frame kept, `out` is the first frame NOT kept.
Everything is whole frame numbers at the project rate. Nothing here touches ffmpeg.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from .timebase import FrameRate

EDL_VERSION = 1


class PlanError(ValueError):
    pass


# --- reading ranges ----------------------------------------------------------

def _endpoint(token: str, fr: FrameRate) -> int:
    t = token.strip().lower()
    try:
        if ":" in t or ";" in t:
            return fr.parse_timecode(t)
        if t.endswith("s"):
            return fr.seconds_to_frames(t[:-1])
        if t.startswith("f"):
            return int(t[1:])
    except ValueError as e:
        raise PlanError(f"cannot read {token.strip()!r}: {e}") from None
    raise PlanError(f"cannot read {token.strip()!r}: write a timecode (00:00:12:05), "
                    "seconds (12.5s) or a frame number (f300)")


def parse_keep_ranges(text: str, fr: FrameRate) -> list[tuple[int, int]]:
    """Read 'IN-OUT' ranges separated by commas or new lines.

    Each end can be a timecode, seconds ('12.5s') or a frame ('f300').
    Example: "00:00:02:00-00:00:09:12, 15s-20s"
    """
    ranges = []
    for part in re.split(r"[,\n]+", text):
        if not part.strip():
            continue
        ends = re.split(r"\s*(?:-|–|\bto\b)\s*", part.strip(), maxsplit=1)
        if len(ends) != 2:
            raise PlanError(f"expected IN-OUT, got {part.strip()!r}")
        a, b = _endpoint(ends[0], fr), _endpoint(ends[1], fr)
        if a < 0 or b <= a:
            raise PlanError(f"range {part.strip()!r} must end after it starts")
        ranges.append((a, b))
    if not ranges:
        raise PlanError("no ranges found")
    return ranges


def merge_ranges(ranges) -> list[tuple[int, int]]:
    """Sort, and join ranges that overlap or touch."""
    out: list[list[int]] = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def invert_ranges(cuts, total_frames: int) -> list[tuple[int, int]]:
    """Turn 'remove these' ranges into 'keep these' ranges."""
    keep, pos = [], 0
    for a, b in merge_ranges(cuts):
        a, b = max(a, 0), min(b, total_frames)
        if a > pos:
            keep.append((pos, a))
        pos = max(pos, b)
    if pos < total_frames:
        keep.append((pos, total_frames))
    return keep


def scene_ranges(analysis: dict, scene_indexes) -> list[tuple[int, int]]:
    """Keep ranges made from scenes found by analyze(), chosen by position."""
    scenes = analysis["scenes"]
    picked = []
    for i in scene_indexes:
        if not 0 <= i < len(scenes):
            raise PlanError(f"scene {i} does not exist (there are {len(scenes)})")
        picked.append((scenes[i]["start_frame"], scenes[i]["end_frame"]))
    return merge_ranges(picked)


# --- the edit list -----------------------------------------------------------

@dataclass(frozen=True)
class Segment:
    source: str
    in_frame: int
    out_frame: int                 # exclusive
    audio_shift_samples: int = 0   # >0 takes the audio from later in the audio source
    audio_source: str | None = None   # take the sound from another source (None = the picture's own sound)

    @property
    def length(self) -> int:
        return self.out_frame - self.in_frame

    @property
    def sound(self) -> str:
        """The source whose audio this segment uses."""
        return self.audio_source or self.source


@dataclass
class EDL:
    title: str
    fps: Fraction
    sources: dict[str, dict] = field(default_factory=dict)    # id -> {"key", "path"}
    segments: list[Segment] = field(default_factory=list)
    shot_cuts: bool = False        # touching pieces of one clip are deliberate shot cuts (One Block): keep them as cuts

    @property
    def frame_rate(self) -> FrameRate:
        return FrameRate(self.fps)

    @property
    def total_frames(self) -> int:
        return sum(s.length for s in self.segments)

    def add_source(self, source_id: str, conform_result) -> None:
        self.sources[source_id] = {"key": conform_result.manifest["key"],
                                   "path": conform_result.manifest["source"]}
        if conform_result.manifest.get("kind") == "audio":
            self.sources[source_id]["kind"] = "audio"          # no picture: usable only as an audio source

    def add_ranges(self, source_id: str, ranges, total_frames: int | None = None,
                   clamp: bool = False, audio_shift_samples: int = 0, audio_source: str | None = None) -> None:
        if source_id not in self.sources:
            raise PlanError(f"unknown source {source_id!r}; call add_source first")
        if audio_source is not None and audio_source not in self.sources:
            raise PlanError(f"unknown audio source {audio_source!r}; call add_source first")
        for a, b in merge_ranges(ranges):
            if total_frames is not None and b > total_frames:
                if not clamp:
                    raise PlanError(f"range ends at frame {b} but the clip has only {total_frames} frames")
                b = total_frames
            if a >= b:
                continue
            self.segments.append(Segment(source_id, a, b, audio_shift_samples, audio_source))

    def validate(self, source_frames: dict[str, int] | None = None,
                 source_samples: dict[str, int] | None = None, sample_rate: int = 48000) -> None:
        if not self.segments:
            raise PlanError("the edit list has no segments")
        for i, s in enumerate(self.segments):
            if s.source not in self.sources:
                raise PlanError(f"segment {i + 1} uses unknown source {s.source!r}")
            if self.sources[s.source].get("kind") == "audio":
                raise PlanError(f"segment {i + 1}: source {s.source!r} has no picture")
            if s.sound not in self.sources:
                raise PlanError(f"segment {i + 1} uses unknown audio source {s.sound!r}")
            if s.in_frame < 0 or s.out_frame <= s.in_frame:
                raise PlanError(f"segment {i + 1} has an invalid range {s.in_frame}-{s.out_frame}")
            if source_frames and s.out_frame > source_frames[s.source]:
                raise PlanError(f"segment {i + 1} ends at frame {s.out_frame}, but source "
                                f"{s.source!r} has only {source_frames[s.source]} frames")
            if source_samples and (s.audio_shift_samples or s.audio_source):
                fr = self.frame_rate
                lo = fr.frames_to_samples(s.in_frame, sample_rate) + s.audio_shift_samples
                hi = fr.frames_to_samples(s.out_frame, sample_rate) + s.audio_shift_samples
                if lo < 0 or hi > source_samples[s.sound]:
                    if s.audio_source:
                        raise PlanError(
                            f"segment {i + 1}: the sound clip {s.sound!r} does not cover this part of the picture "
                            f"(it needs {lo / sample_rate:.2f}s to {hi / sample_rate:.2f}s of it, "
                            f"the clip is {source_samples[s.sound] / sample_rate:.2f}s long)")
                    raise PlanError(f"segment {i + 1}: the audio shift moves the audio outside the clip")
        # same-source neighbours that are really one continuous piece should have been merged
        for a, b in zip(self.segments, self.segments[1:]):
            if not self.shot_cuts and (a.source == b.source and a.out_frame == b.in_frame
                    and a.audio_shift_samples == b.audio_shift_samples and a.audio_source == b.audio_source):
                raise PlanError("two touching segments of the same clip should be one; merge them")

    # --- saving ---
    def to_dict(self) -> dict:
        return {"version": EDL_VERSION, "title": self.title,
                "fps": f"{self.fps.numerator}/{self.fps.denominator}",
                **({"shot_cuts": True} if self.shot_cuts else {}),
                "sources": self.sources,
                "segments": [{"source": s.source, "in": s.in_frame, "out": s.out_frame,
                              "audio_shift_samples": s.audio_shift_samples,
                              **({"audio_source": s.audio_source} if s.audio_source else {})}
                             for s in self.segments]}

    @classmethod
    def from_dict(cls, d: dict) -> "EDL":
        if d.get("version") != EDL_VERSION:
            raise PlanError(f"unsupported edit list version {d.get('version')!r}")
        try:
            return cls(d["title"], Fraction(d["fps"]), dict(d["sources"]),
                       [Segment(s["source"], int(s["in"]), int(s["out"]),
                                int(s.get("audio_shift_samples", 0)), s.get("audio_source")) for s in d["segments"]],
                       bool(d.get("shot_cuts", False)))
        except (KeyError, TypeError, ValueError, ZeroDivisionError) as e:
            raise PlanError(f"damaged edit list: {e}") from None

    def save(self, path) -> None:
        path = Path(path)
        tmp = path.with_suffix(path.suffix + f".tmp-{os.getpid()}")
        tmp.write_text(json.dumps(self.to_dict(), indent=2))
        os.replace(tmp, path)

    @classmethod
    def load(cls, path) -> "EDL":
        try:
            return cls.from_dict(json.loads(Path(path).read_text()))
        except (OSError, ValueError) as e:
            if isinstance(e, PlanError):
                raise
            raise PlanError(f"cannot read edit list {path}: {e}") from None


def merge_touching(segments: list[Segment]) -> list[Segment]:
    """Join neighbouring segments that continue the same clip without a gap."""
    out: list[Segment] = []
    for s in segments:
        if out and out[-1].source == s.source and out[-1].out_frame == s.in_frame \
                and out[-1].audio_shift_samples == s.audio_shift_samples \
                and out[-1].audio_source == s.audio_source:
            p = out.pop()
            s = Segment(p.source, p.in_frame, s.out_frame, p.audio_shift_samples, p.audio_source)
        out.append(s)
    return out
