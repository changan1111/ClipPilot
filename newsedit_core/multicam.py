"""Several synced camera sources on one timeline.

The timeline is the reference clip's own time. Every other source has ONE offset, in audio samples (exact), meaning
the same convention as sync.py: offset > 0 = that source's content happens LATER than on the reference.
A picture source's frame for timeline frame t is  t + round(offset_in_frames).  The sound always comes from one audio
source (a recorder, or one of the cameras) at sample-exact offset, so picture is placed to the nearest frame and the
sound is never moved by the picture rounding.

`MultiCam.compile()` turns "which camera is on air at each moment" (decisions, in timeline frames) into an ordinary EDL.
The EDL stays the single source of truth for rendering: nothing in render, verify or deliver changes.

A source whose sync was not confident (or whose offset was changed by hand) is *unconfirmed*, and compile() refuses to use
it until an editor confirms it, as in the stage 8 sync screen.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from .config import ProjectConfig
from .plan import EDL, PlanError, Segment, merge_touching
from .timebase import FrameRate

MULTICAM_VERSION = 1
ORIGINS = ("auto", "pattern", "manual")


class MultiCamError(PlanError):
    pass


@dataclass(frozen=True)
class Decision:
    """On air from timeline frame `in_frame` up to (not including) `out_frame`, from `camera`."""
    in_frame: int
    out_frame: int
    camera: str
    origin: str = "manual"

    @property
    def length(self) -> int:
        return self.out_frame - self.in_frame


@dataclass
class Source:
    id: str
    key: str
    path: str
    kind: str = "video"               # "video" (picture and sound) or "audio" (sound only)
    offset_samples: int = 0           # see module docstring; the reference has 0
    confirmed: bool = False
    frames: int | None = None         # picture length of the conformed master (None for audio-only)
    samples: int = 0                  # sound length of the conformed master, at the project audio rate
    sync: dict | None = None          # summary of the last automatic sync (ratio, lag_ms, confident, candidates)


@dataclass
class MultiCam:
    title: str
    fps: Fraction
    reference: str = ""
    audio: str = ""                   # id of the source whose sound is used
    sample_rate: int = 48000
    sources: dict[str, Source] = field(default_factory=dict)
    decisions: list[Decision] = field(default_factory=list)    # what the last rule chose (origin "auto" or "pattern")
    overrides: list[Decision] = field(default_factory=list)    # the editor's corrections (origin "manual"); they always win
    min_shot_seconds: float = 2.0                              # the shortest shot the rules were asked for

    @property
    def frame_rate(self) -> FrameRate:
        return FrameRate(self.fps)

    # --- building -----------------------------------------------------------
    def add_source(self, source_id: str, conform_result, cfg: ProjectConfig | None = None, reference: bool = False,
                   audio: bool = False) -> Source:
        """Add a conformed clip. The first source added, or one added with reference=True, defines the timeline."""
        from .render import _audio_seconds, master_frames
        from .probe import probe
        cfg = cfg or ProjectConfig()
        if source_id in self.sources:
            raise MultiCamError(f"source {source_id!r} already exists")
        m = conform_result.manifest
        kind = "audio" if m.get("kind") == "audio" else "video"
        if kind == "audio":
            frames, samples = None, int(round(_audio_seconds(conform_result.conformed) * self.sample_rate))
        else:
            info = probe(conform_result.conformed)
            frames = master_frames(conform_result.conformed, self.frame_rate)
            samples = int(round((info.audio.duration or info.duration) * self.sample_rate)) if info.audio else 0
        s = Source(source_id, m["key"], m["source"], kind, 0, False, frames, samples)
        self.sources[source_id] = s
        if reference or not self.reference:
            self.reference = source_id
            s.confirmed = True
        if audio or (not self.audio and samples):
            if audio or not self.audio:
                self.audio = source_id
        return s

    def cameras(self) -> list[str]:
        return [i for i, s in self.sources.items() if s.kind == "video"]

    # --- sync ---------------------------------------------------------------
    def apply_sync(self, source_id: str, review: dict) -> Source:
        """Store the result of syncreview.review(reference, this source). Confident matches are confirmed at once."""
        s = self._source(source_id)
        if source_id == self.reference:
            raise MultiCamError("the reference clip defines the timeline; it has no offset to measure")
        s.offset_samples = int(round(float(review["lag_seconds"]) * self.sample_rate))
        s.confirmed = bool(review["confident"])
        s.sync = {"confident": bool(review["confident"]), "ratio": review.get("ratio"),
                  "lag_ms": review.get("lag_ms"), "off_grid_ms": review.get("off_grid_ms"),
                  "candidates": review.get("candidates", [])[:5], "coverage_note": review.get("coverage_note", "")}
        return s

    def set_offset(self, source_id: str, offset_samples: int, confirm: bool = False) -> Source:
        """An editor's choice of offset. A source whose sync was not confident (or not yet confirmed) becomes unconfirmed
        again, and stays so until confirm() is called (the screen does that when the waveforms are ticked as lined up)."""
        s = self._source(source_id)
        if source_id == self.reference:
            raise MultiCamError("the reference clip's offset is always 0")
        if not isinstance(offset_samples, int) or isinstance(offset_samples, bool):
            raise MultiCamError("offset_samples must be a whole number of samples")
        if abs(offset_samples) > 120 * self.sample_rate:
            raise MultiCamError("offset is more than 2 minutes")
        was_trusted = s.confirmed and bool(s.sync and s.sync.get("confident"))
        s.offset_samples = offset_samples
        s.confirmed = True if confirm else was_trusted
        return s

    def confirm(self, source_id: str) -> None:
        self._source(source_id).confirmed = True

    def unconfirmed(self) -> list[str]:
        return [i for i, s in self.sources.items() if not s.confirmed]

    # --- placing picture and sound on the timeline ----------------------------
    def offset_frames(self, source_id: str) -> int:
        """Whole frames to add to a timeline frame to get this camera's frame (nearest frame)."""
        s = self._source(source_id)
        return self.frame_rate.seconds_to_frames(Fraction(s.offset_samples, self.sample_rate), "round")

    def picture_coverage(self, camera: str) -> tuple[int, int]:
        """Timeline frames [lo, hi) for which this camera has picture."""
        s = self._source(camera)
        if s.kind != "video" or s.frames is None:
            raise MultiCamError(f"source {camera!r} has no picture")
        off = self.offset_frames(camera)
        return -off, s.frames - off

    def audio_coverage(self) -> tuple[int, int]:
        """Timeline frames [lo, hi) for which the chosen sound source has sound (sample-exact)."""
        s, fr, sr = self._source(self.audio), self.frame_rate, self.sample_rate
        lo = math.ceil(Fraction(-s.offset_samples, sr) * fr.fps)
        while fr.frames_to_samples(lo, sr) + s.offset_samples < 0:
            lo += 1
        hi = math.floor(Fraction(s.samples - s.offset_samples, sr) * fr.fps)
        while hi > lo and fr.frames_to_samples(hi, sr) + s.offset_samples > s.samples:
            hi -= 1
        return lo, hi

    def timeline_range(self) -> tuple[int, int]:
        """Frames [lo, hi) with sound and at least one camera: the part that can go on air."""
        a_lo, a_hi = self.audio_coverage()
        covers = [self.picture_coverage(c) for c in self.cameras()]
        if not covers:
            raise MultiCamError("there is no camera")
        lo, hi = max(a_lo, min(c[0] for c in covers)), min(a_hi, max(c[1] for c in covers))
        return (lo, max(lo, hi))

    def cameras_covering(self, a: int, b: int) -> list[str]:
        """Cameras that have picture for all of timeline frames [a, b), and are confirmed."""
        out = []
        for c in self.cameras():
            lo, hi = self.picture_coverage(c)
            if lo <= a and b <= hi and self.sources[c].confirmed:
                out.append(c)
        return out

    # --- decisions -> edit list ------------------------------------------------
    def validate_decisions(self, decisions) -> None:
        if not decisions:
            raise MultiCamError("there are no decisions: nothing is on air")
        prev = None
        for i, d in enumerate(decisions):
            n = i + 1
            if d.origin not in ORIGINS:
                raise MultiCamError(f"decision {n}: unknown origin {d.origin!r}")
            if d.out_frame <= d.in_frame:
                raise MultiCamError(f"decision {n} has an invalid range {d.in_frame}-{d.out_frame}")
            if d.camera not in self.sources or self.sources[d.camera].kind != "video":
                raise MultiCamError(f"decision {n} uses {d.camera!r}, which is not a camera of this project")
            if prev is not None and d.in_frame < prev.out_frame:
                raise MultiCamError(f"decision {n} starts at {d.in_frame}, before the previous one ends ({prev.out_frame})")
            lo, hi = self.picture_coverage(d.camera)
            if d.in_frame < lo or d.out_frame > hi:
                raise MultiCamError(f"decision {n}: camera {d.camera!r} has picture only for timeline frames {lo}-{hi}, "
                                    f"but {d.in_frame}-{d.out_frame} was asked for")
            prev = d
        a_lo, a_hi = self.audio_coverage()
        if decisions[0].in_frame < a_lo or decisions[-1].out_frame > a_hi:
            raise MultiCamError(f"the sound source {self.audio!r} covers timeline frames {a_lo}-{a_hi}, "
                                f"but the decisions run {decisions[0].in_frame}-{decisions[-1].out_frame}")

    def compile(self, decisions=None) -> EDL:
        """An ordinary EDL: picture from the chosen camera, sound from the chosen sound source, sample-exact."""
        decisions = list(self.effective() if decisions is None else decisions)
        decisions.sort(key=lambda d: d.in_frame)
        self.validate_decisions(decisions)
        used = {d.camera for d in decisions} | {self.audio}
        pending = sorted(i for i in used if not self.sources[i].confirmed)
        if pending:
            raise MultiCamError("not confirmed yet: " + ", ".join(pending)
                                + ". Check the sync of each and confirm it before using it.")
        fr, sr, aud = self.frame_rate, self.sample_rate, self.sources[self.audio]
        edl = EDL(self.title, self.fps)
        for i in sorted(used):
            s = self.sources[i]
            edl.sources[i] = {"key": s.key, "path": s.path, **({"kind": "audio"} if s.kind == "audio" else {})}
        segs = []
        for d in decisions:
            off = self.offset_frames(d.camera)
            in_f, out_f = d.in_frame + off, d.out_frame + off
            # the sound wanted for timeline frame t starts at sample fts(t) + audio offset; render reads from
            # fts(picture frame) + shift, so the shift carries the difference (the sub-frame part of the picture rounding)
            shift = fr.frames_to_samples(d.in_frame, sr) + aud.offset_samples - fr.frames_to_samples(in_f, sr)
            segs.append(Segment(d.camera, in_f, out_f, shift, self.audio))
        edl.segments = merge_touching(segs)
        return edl

    # --- manual overrides ------------------------------------------------------
    def ok(self, camera: str, a: int, b: int) -> bool:
        """May `camera` be on air for timeline frames [a, b)? It must exist, have picture there and be confirmed."""
        s = self.sources.get(camera)
        if s is None or s.kind != "video" or not s.confirmed:
            return False
        lo, hi = self.picture_coverage(camera)
        return lo <= a and b <= hi

    def override(self, a: int, b: int, camera: str) -> None:
        """Put `camera` on air for timeline frames [a, b), whatever the rules chose. Earlier overrides it overlaps are trimmed."""
        if b <= a:
            raise MultiCamError(f"override {a}-{b} must end after it starts")
        if camera not in self.sources or self.sources[camera].kind != "video":
            raise MultiCamError(f"{camera!r} is not a camera of this project")
        lo, hi = self.picture_coverage(camera)
        if a < lo or b > hi:
            raise MultiCamError(f"camera {camera!r} has picture only for timeline frames {lo}-{hi}, but {a}-{b} was asked for")
        self.overrides = _subtract(self.overrides, a, b) + [Decision(a, b, camera, "manual")]
        self.overrides.sort(key=lambda d: d.in_frame)

    def clear_override(self, a: int, b: int) -> None:
        """Give timeline frames [a, b) back to the rules."""
        self.overrides = _subtract(self.overrides, a, b)

    def effective(self) -> list[Decision]:
        """What is on air: the rules' choices with the editor's overrides laid over them. Overrides are kept exactly; the
        rules' choices are trimmed around them, and a leftover piece shorter than the minimum shot joins a neighbour."""
        min_f = max(1, self.frame_rate.seconds_to_frames(Fraction(str(self.min_shot_seconds)), "round"))
        return apply_overrides(self.decisions, self.overrides, self.ok, min_f)

    # --- saving ----------------------------------------------------------------
    def to_dict(self) -> dict:
        return {"version": MULTICAM_VERSION, "title": self.title, "fps": f"{self.fps.numerator}/{self.fps.denominator}",
                "reference": self.reference, "audio": self.audio, "sample_rate": self.sample_rate,
                "sources": {i: {"key": s.key, "path": s.path, "kind": s.kind, "offset_samples": s.offset_samples,
                                "confirmed": s.confirmed, "frames": s.frames, "samples": s.samples, "sync": s.sync}
                            for i, s in self.sources.items()},
                "min_shot_seconds": self.min_shot_seconds,
                "decisions": [{"in": d.in_frame, "out": d.out_frame, "camera": d.camera, "origin": d.origin}
                              for d in self.decisions],
                "overrides": [{"in": d.in_frame, "out": d.out_frame, "camera": d.camera, "origin": "manual"}
                              for d in self.overrides]}

    @classmethod
    def from_dict(cls, d: dict) -> "MultiCam":
        if d.get("version") != MULTICAM_VERSION:
            raise MultiCamError(f"unsupported multicam project version {d.get('version')!r}")
        try:
            mc = cls(d["title"], Fraction(d["fps"]), d["reference"], d["audio"], int(d["sample_rate"]))
            for i, s in d["sources"].items():
                mc.sources[i] = Source(i, s["key"], s["path"], s.get("kind", "video"), int(s["offset_samples"]),
                                       bool(s["confirmed"]), s.get("frames"), int(s.get("samples", 0)), s.get("sync"))
            mc.decisions = [Decision(int(x["in"]), int(x["out"]), x["camera"], x.get("origin", "manual"))
                            for x in d["decisions"]]
            mc.overrides = [Decision(int(x["in"]), int(x["out"]), x["camera"], "manual") for x in d.get("overrides", [])]
            mc.min_shot_seconds = float(d.get("min_shot_seconds", 2.0))
        except (KeyError, TypeError, ValueError, ZeroDivisionError) as e:
            raise MultiCamError(f"damaged multicam project: {e}") from None
        for name in (mc.reference, mc.audio):
            if name not in mc.sources:
                raise MultiCamError(f"damaged multicam project: unknown source {name!r}")
        return mc

    def save(self, path) -> None:
        path = Path(path)
        tmp = path.with_suffix(path.suffix + f".tmp-{os.getpid()}")
        tmp.write_text(json.dumps(self.to_dict(), indent=2))
        os.replace(tmp, path)

    @classmethod
    def load(cls, path) -> "MultiCam":
        try:
            return cls.from_dict(json.loads(Path(path).read_text()))
        except (OSError, ValueError) as e:
            if isinstance(e, PlanError):
                raise
            raise MultiCamError(f"cannot read multicam project {path}: {e}") from None

    def _source(self, source_id: str) -> Source:
        if source_id not in self.sources:
            raise MultiCamError(f"unknown source {source_id!r}")
        return self.sources[source_id]


def sync_sources(reference, targets: dict, cfg: ProjectConfig | None = None, progress=None) -> dict[str, dict]:
    """Per-camera sync review: `reference` and each target are ConformResult objects. Returns {id: review data}
    in the form syncreview.review() gives (offset, confidence, candidates, waveform overview), one entry per source."""
    from .syncreview import review
    out = {}
    for n, (sid, res) in enumerate(targets.items()):
        if progress:
            progress("sync", n, len(targets), sid)
        out[sid] = review(reference, res, cfg)
    if progress:
        progress("sync", len(targets), len(targets), "")
    return out


def _subtract(decisions, a: int, b: int) -> list[Decision]:
    """The decisions with timeline frames [a, b) taken out (a decision spanning it is split in two)."""
    out = []
    for d in decisions:
        if d.out_frame <= a or d.in_frame >= b:
            out.append(d)
            continue
        if d.in_frame < a:
            out.append(Decision(d.in_frame, a, d.camera, d.origin))
        if d.out_frame > b:
            out.append(Decision(b, d.out_frame, d.camera, d.origin))
    return out


def apply_overrides(auto, overrides, ok, min_frames: int) -> list[Decision]:
    """Lay manual decisions over the rules' decisions. `ok(camera, a, b)` says whether a camera may cover a range."""
    out = list(auto)
    for o in sorted(overrides, key=lambda d: d.in_frame):
        out = _subtract(out, o.in_frame, o.out_frame)
    out = sorted(out + [Decision(o.in_frame, o.out_frame, o.camera, "manual") for o in overrides],
                 key=lambda d: d.in_frame)
    # a rules' piece left shorter than the minimum shot takes the camera of a neighbour it touches (never changes a manual one)
    handled: set = set()                 # each short piece is reassigned at most once, so two neighbours cannot tug it back and forth
    changed = True
    while changed:
        changed = False
        for i, d in enumerate(out):
            if d.origin == "manual" or d.length >= min_frames or (d.in_frame, d.out_frame) in handled:
                continue
            near = [n for n in (out[i - 1] if i else None, out[i + 1] if i + 1 < len(out) else None)
                    if n is not None and (n.out_frame == d.in_frame or n.in_frame == d.out_frame)
                    and n.camera != d.camera and ok(n.camera, d.in_frame, d.out_frame)]
            if not near:
                continue
            n = max(near, key=lambda n: (n.origin != "manual", n.length))
            out[i] = Decision(d.in_frame, d.out_frame, n.camera, d.origin)
            handled.add((d.in_frame, d.out_frame))
            changed = True
    return out
