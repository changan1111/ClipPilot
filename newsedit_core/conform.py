"""Conform step: turn any clip into the house format, once, and cache it.

Outputs, in <cache>/<fingerprint>-<settings>/ :
  conformed.mov   constant frame rate, 48 kHz PCM audio, closed GOP (the edit master)
  proxy.mp4       small video-only copy for analysis and thumbnails
  sync_8k.wav     mono 8 kHz audio for sync analysis
  manifest.json   what was done and what the source was
"""
from __future__ import annotations

import dataclasses
import json
import os
import shutil
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from .config import ProjectConfig
from .fingerprint import fingerprint
from .probe import MediaInfo, ProbeError, probe, timestamps_constant, video_timestamps
from .proc import ToolError, require_tools, run


class ConformError(RuntimeError):
    pass


@dataclass
class ConformResult:
    directory: Path
    conformed: Path
    proxy: Path | None
    sync_audio: Path
    manifest: dict
    cache_hit: bool


def _json_default(o):
    if isinstance(o, Fraction):
        return f"{o.numerator}/{o.denominator}"
    if dataclasses.is_dataclass(o):
        return dataclasses.asdict(o)
    raise TypeError(type(o))


def _ensure_space(directory: Path, src_size: int) -> None:
    needed = 4 * src_size + 256 * 1024 * 1024
    free = shutil.disk_usage(directory).free
    if free < needed:
        raise ConformError(
            f"not enough free disk space in {directory}: need about "
            f"{needed // 2**20} MB, have {free // 2**20} MB")


def _conform_cmd(src: str, out: Path, info: MediaInfo, cfg: ProjectConfig) -> list[str]:
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", src]
    if info.audio is None:
        cmd += ["-f", "lavfi", "-i", f"anullsrc=r={cfg.audio_rate}:cl=stereo"]
    cmd += ["-map", "0:v:0", "-map", "0:a:0" if info.audio else "1:a:0"]
    vf = f"fps={cfg.fps_arg},scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"
    ts = cfg.fps.numerator if cfg.fps.denominator != 1 else cfg.fps.numerator * 1000
    cmd += ["-vf", vf, "-c:v", "libx264", "-preset", cfg.preset, "-crf", str(cfg.crf),
            "-g", str(cfg.gop), "-keyint_min", str(cfg.gop), "-sc_threshold", "0",
            "-x264-params", "open-gop=0", "-video_track_timescale", str(ts)]
    if info.audio:
        cmd += ["-af", f"aresample={cfg.audio_rate}:async=1:first_pts=0"]
    cmd += ["-ar", str(cfg.audio_rate), "-ac", str(cfg.audio_channels), "-c:a", "pcm_s16le"]
    if info.audio is None:
        cmd += ["-shortest"]
    cmd.append(str(out))
    return cmd


def _derive_cmd(conformed: Path, proxy: Path, wav: Path, cfg: ProjectConfig) -> list[str]:
    return ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", str(conformed),
            "-map", "0:v:0", "-an", "-vf", f"scale=-2:{cfg.proxy_height},format=yuv420p",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", str(cfg.proxy_crf),
            "-g", str(cfg.gop), "-movflags", "+faststart", str(proxy),
            "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(cfg.sync_rate),
            "-c:a", "pcm_s16le", str(wav)]


def _check(cmd_result, what: str) -> None:
    if cmd_result.returncode != 0:
        raise ConformError(f"{what} failed: {cmd_result.stderr.strip()[-600:]}")


def _verify(conformed: Path, src_info: MediaInfo, cfg: ProjectConfig) -> MediaInfo:
    out = probe(conformed)
    frame = float(1 / cfg.fps)
    if out.video.r_frame_rate != cfg.fps:
        raise ConformError(f"output frame rate is {out.video.r_frame_rate}, expected {cfg.fps}")
    if not timestamps_constant(video_timestamps(conformed)):
        raise ConformError("output frame spacing is not constant")
    if out.audio is None or out.audio.sample_rate != cfg.audio_rate:
        raise ConformError("output audio is not at the house sample rate")
    if abs(out.duration - src_info.duration) > 3 * frame:
        raise ConformError(
            f"duration changed too much: source {src_info.duration:.3f}s, "
            f"output {out.duration:.3f}s")
    return out


def _load_valid(directory: Path):
    m = directory / "manifest.json"
    try:
        manifest = json.loads(m.read_text())
        files = [directory / manifest["files"][k] for k in ("conformed", "proxy", "sync_audio")]
        if manifest.get("complete") and all(f.is_file() and f.stat().st_size > 0 for f in files):
            return manifest, files
    except (OSError, ValueError, KeyError):
        pass
    return None


def conform(src, cache_root, cfg: ProjectConfig | None = None) -> ConformResult:
    cfg = cfg or ProjectConfig()
    require_tools()
    src = os.fspath(Path(src).resolve())
    cache_root = Path(cache_root)
    cache_root.mkdir(parents=True, exist_ok=True)

    key = f"{fingerprint(src)[:32]}-{cfg.settings_hash()}"
    final = cache_root / key
    if final.exists():
        loaded = _load_valid(final)
        if loaded:
            manifest, (c, p, w) = loaded
            return ConformResult(final, c, p, w, manifest, cache_hit=True)
        shutil.rmtree(final, ignore_errors=True)   # half-written or damaged entry

    info = probe(src)
    _ensure_space(cache_root, info.size)
    tmp = cache_root / f".tmp-{key}-{os.getpid()}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    try:
        timeout = max(300.0, info.duration * 20)
        conformed, proxy, wav = tmp / "conformed.mov", tmp / "proxy.mp4", tmp / "sync_8k.wav"
        try:
            _check(run(_conform_cmd(src, conformed, info, cfg), timeout), "conform")
            _check(run(_derive_cmd(conformed, proxy, wav, cfg), timeout), "proxy and sync audio")
        except ToolError as e:
            raise ConformError(str(e)) from None
        for f in (conformed, proxy, wav):
            if not f.is_file() or f.stat().st_size == 0:
                raise ConformError(f"{f.name} was not produced")
        out = _verify(conformed, info, cfg)
        manifest = {
            "complete": True, "key": key, "source": src, "source_info": info,
            "source_was_vfr": info.is_vfr, "source_av_start_offset": info.av_start_offset,
            "settings": {"fps": cfg.fps, "audio_rate": cfg.audio_rate, "gop": cfg.gop,
                         "version": cfg.version},
            "output_duration": out.duration, "warnings": info.warnings,
            "files": {"conformed": conformed.name, "proxy": proxy.name, "sync_audio": wav.name},
        }
        (tmp / "manifest.json").write_text(json.dumps(manifest, indent=2, default=_json_default))
        try:
            os.rename(tmp, final)          # atomic publish into the cache
        except OSError:
            if not final.exists():
                raise
            shutil.rmtree(tmp, ignore_errors=True)   # another process got there first
        manifest = json.loads((final / "manifest.json").read_text())
        return ConformResult(final, final / "conformed.mov", final / "proxy.mp4",
                             final / "sync_8k.wav", manifest, cache_hit=False)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
