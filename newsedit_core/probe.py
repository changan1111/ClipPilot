"""ffprobe wrapper. Reports what a file really is, including variable frame rate."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from fractions import Fraction
from statistics import median

from .proc import ToolError, require_tools, run


class ProbeError(RuntimeError):
    pass


def _rate(text) -> Fraction | None:
    try:
        r = Fraction(str(text))
    except (ValueError, ZeroDivisionError):
        return None
    return r if r > 0 else None


def _float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


@dataclass
class VideoInfo:
    codec: str
    width: int
    height: int
    r_frame_rate: Fraction | None
    avg_frame_rate: Fraction | None
    start_time: float
    duration: float | None


@dataclass
class AudioInfo:
    codec: str
    sample_rate: int
    channels: int
    start_time: float
    duration: float | None


@dataclass
class MediaInfo:
    path: str
    size: int
    duration: float
    video: VideoInfo
    audio: AudioInfo | None
    is_vfr: bool
    vfr_reason: str = ""
    warnings: list[str] = field(default_factory=list)

    @property
    def av_start_offset(self) -> float | None:
        """Audio start minus video start, in seconds."""
        if self.audio is None:
            return None
        return self.audio.start_time - self.video.start_time


def video_timestamps(path, limit: int | None = None, timeout: float = 120) -> list[float]:
    """Sorted presentation times of video packets (first `limit` if given)."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0",
           "-show_entries", "packet=pts_time", "-of", "json"]
    if limit:
        cmd += ["-read_intervals", f"%+#{limit}"]
    cmd.append(str(path))
    res = run(cmd, timeout)
    if res.returncode != 0:
        raise ProbeError(f"could not read timestamps: {res.stderr.strip()[:300]}")
    pkts = json.loads(res.stdout or "{}").get("packets", [])
    return sorted(float(p["pts_time"]) for p in pkts if p.get("pts_time") not in (None, "N/A"))


def timestamps_constant(ts: list[float]) -> bool:
    if len(ts) < 3:
        return True
    deltas = [b - a for a, b in zip(ts, ts[1:])]
    med = median(deltas)
    tol = max(0.001, 0.05 * med)
    return (max(deltas) - min(deltas)) <= tol


def probe(path) -> MediaInfo:
    require_tools()
    path = os.fspath(path)
    if not os.path.isfile(path):
        raise ProbeError(f"file not found: {path}")
    size = os.path.getsize(path)
    if size == 0:
        raise ProbeError(f"file is empty: {path}")
    try:
        res = run(["ffprobe", "-v", "error", "-show_format", "-show_streams",
                   "-of", "json", path], timeout=60)
    except ToolError as e:
        raise ProbeError(str(e)) from None
    if res.returncode != 0:
        raise ProbeError(f"not a readable media file: {res.stderr.strip()[:300] or 'unknown error'}")
    data = json.loads(res.stdout or "{}")
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if v is None:
        raise ProbeError("no video stream found")

    fmt_dur = _float(data.get("format", {}).get("duration"))
    video = VideoInfo(
        codec=v.get("codec_name", "?"), width=int(v.get("width", 0)), height=int(v.get("height", 0)),
        r_frame_rate=_rate(v.get("r_frame_rate")), avg_frame_rate=_rate(v.get("avg_frame_rate")),
        start_time=_float(v.get("start_time")) or 0.0, duration=_float(v.get("duration")))
    audio = None
    if a is not None:
        audio = AudioInfo(
            codec=a.get("codec_name", "?"), sample_rate=int(a.get("sample_rate", 0) or 0),
            channels=int(a.get("channels", 0) or 0),
            start_time=_float(a.get("start_time")) or 0.0, duration=_float(a.get("duration")))
    duration = fmt_dur or video.duration or 0.0
    if duration <= 0:
        raise ProbeError("file has no readable duration")

    # Variable frame rate: nominal and average rates disagree, or packet gaps vary.
    is_vfr, reason = False, ""
    if video.r_frame_rate and video.avg_frame_rate:
        if abs(video.r_frame_rate - video.avg_frame_rate) / video.r_frame_rate > Fraction(5, 1000):
            is_vfr, reason = True, "average rate differs from nominal rate"
    if not is_vfr:
        try:
            if not timestamps_constant(video_timestamps(path, limit=300)):
                is_vfr, reason = True, "frame spacing is uneven"
        except (ProbeError, ToolError):
            pass

    warnings = []
    if audio is None:
        warnings.append("no audio stream; silent audio will be added")
    return MediaInfo(path=path, size=size, duration=duration, video=video, audio=audio,
                     is_vfr=is_vfr, vfr_reason=reason, warnings=warnings)
