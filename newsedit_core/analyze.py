"""Analysis from the proxy and sync audio: scene cuts, black, silence, thumbnails.

Everything is stored as exact frame numbers at the project rate, written
atomically to analysis.json beside the conformed files, and reused on later runs.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from .conform import ConformResult
from .config import ProjectConfig
from .probe import probe
from .proc import ToolError, run
from .timebase import FrameRate

ANALYSIS_VERSION = 1


class AnalyzeError(RuntimeError):
    pass


@dataclass(frozen=True)
class AnalyzeOptions:
    scene_threshold: float = 0.30     # 0..1, lower finds more cuts
    black_min_seconds: float = 0.10
    black_pixel_threshold: float = 0.98
    silence_db: float = -50.0
    silence_min_seconds: float = 0.30
    thumbnails: bool = True
    max_thumbnails: int = 200

    def key(self) -> str:
        return json.dumps(self.__dict__, sort_keys=True)


def _ffmpeg_info(args: list[str], timeout: float) -> str:
    res = run(["ffmpeg", "-nostdin", "-hide_banner", "-v", "info", *args], timeout)
    if res.returncode != 0:
        raise AnalyzeError(f"ffmpeg analysis failed: {res.stderr.strip()[-400:]}")
    return res.stderr


def _scene_times(proxy: Path, threshold: float, timeout: float) -> list[float]:
    out = _ffmpeg_info(["-i", str(proxy), "-an",
                        "-vf", f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"], timeout)
    return [float(m) for m in re.findall(r"pts_time:\s*([0-9.]+)", out)]


def _black_intervals(proxy: Path, o: AnalyzeOptions, timeout: float) -> list[tuple[float, float]]:
    out = _ffmpeg_info(["-i", str(proxy), "-an", "-vf",
                        f"blackdetect=d={o.black_min_seconds}:pic_th={o.black_pixel_threshold}",
                        "-f", "null", "-"], timeout)
    return [(float(a), float(b)) for a, b in
            re.findall(r"black_start:([0-9.]+)\s+black_end:([0-9.]+)", out)]


def _silence_intervals(wav: Path, o: AnalyzeOptions, duration: float, timeout: float):
    out = _ffmpeg_info(["-i", str(wav), "-af",
                        f"silencedetect=n={o.silence_db}dB:d={o.silence_min_seconds}",
                        "-f", "null", "-"], timeout)
    starts = [float(x) for x in re.findall(r"silence_start:\s*(-?[0-9.]+)", out)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", out)]
    if len(starts) == len(ends) + 1:      # silence runs to the end of the file
        ends.append(duration)
    return [(max(0.0, a), b) for a, b in zip(starts, ends)]


def _thumb(proxy: Path, t: float, out: Path, timeout: float) -> bool:
    res = run(["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", "-ss", f"{t:.3f}",
               "-i", str(proxy), "-frames:v", "1", "-vf", "scale=320:-2", "-q:v", "5", str(out)], timeout)
    return res.returncode == 0 and out.is_file() and out.stat().st_size > 0


def analyze(result: ConformResult, cfg: ProjectConfig | None = None,
            options: AnalyzeOptions | None = None) -> dict:
    cfg, o = cfg or ProjectConfig(), options or AnalyzeOptions()
    fr = FrameRate(cfg.fps)
    target = result.directory / "analysis.json"
    try:
        cached = json.loads(target.read_text())
        if cached.get("version") == ANALYSIS_VERSION and cached.get("options") == o.key():
            cached["cache_hit"] = True
            return cached
    except (OSError, ValueError):
        pass

    try:
        pinfo = probe(result.proxy)
        t0 = pinfo.video.start_time
        duration = float(result.manifest["output_duration"])
        timeout = max(120.0, duration * 10)
        total_frames = fr.seconds_to_frames(duration, "floor")

        def frame_of(t: float, mode: str = "round") -> int:
            return min(max(0, fr.seconds_to_frames(max(0.0, t - t0), mode)), total_frames)

        cuts = sorted({frame_of(t) for t in _scene_times(result.proxy, o.scene_threshold, timeout)} - {0})
        bounds = [0, *cuts, total_frames]
        scenes = [{"start_frame": a, "end_frame": b, "start_tc": fr.format_timecode(a),
                   "length_frames": b - a} for a, b in zip(bounds, bounds[1:]) if b > a]

        if o.thumbnails:
            thumbs = result.directory / "thumbs"
            thumbs.mkdir(exist_ok=True)
            for i, s in enumerate(scenes[: o.max_thumbnails]):
                mid = float(fr.frames_to_seconds((s["start_frame"] + s["end_frame"]) // 2)) + t0
                name = f"scene_{i:04d}.jpg"
                s["thumbnail"] = f"thumbs/{name}" if _thumb(result.proxy, mid, thumbs / name, 60) else None

        black = [{"start_frame": frame_of(a), "end_frame": frame_of(b),
                  "start_tc": fr.format_timecode(frame_of(a))}
                 for a, b in _black_intervals(result.proxy, o, timeout)]
        silence = [{"start_frame": frame_of(a + t0), "end_frame": frame_of(b + t0),
                    "start_tc": fr.format_timecode(frame_of(a + t0))}
                   for a, b in _silence_intervals(result.sync_audio, o, duration, timeout)]
    except ToolError as e:
        raise AnalyzeError(str(e)) from None

    data = {"version": ANALYSIS_VERSION, "options": o.key(), "fps": f"{cfg.fps.numerator}/{cfg.fps.denominator}",
            "duration_seconds": duration, "total_frames": total_frames,
            "scenes": scenes, "black": black, "silence": silence, "cache_hit": False}
    tmp = target.with_suffix(f".tmp-{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, target)                      # atomic
    return data
