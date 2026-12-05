"""Conform for audio-only clips (a recorder's WAV, an MP3 feed) so they can be used as the sound of a picture clip.

Outputs, in <cache>/a-<fingerprint>-<settings>/ :
  conformed.wav   48 kHz 16-bit PCM in the house channel count
  sync_8k.wav     mono 8 kHz audio for sync analysis
  manifest.json   same shape as a video conform, with "kind": "audio"

`conform_for_audio` is the one entry point: a clip that has picture is conformed normally, an audio-only clip
goes through the audio route. Either way the result can be a sync reference/target and an EDL audio source.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from .config import ProjectConfig
from .conform import ConformError, ConformResult, _check, _ensure_space, conform
from .fingerprint import fingerprint
from .probe import ProbeError, probe
from .proc import ToolError, require_tools, run


def _audio_info(src: str) -> tuple[bool, float]:
    """(has_video, audio_duration_seconds). Raises ProbeError if there is no audio at all."""
    if not Path(src).is_file() or Path(src).stat().st_size == 0:
        raise ProbeError(f"file is missing or empty: {src}")
    res = run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", src], 60)
    if res.returncode != 0:
        raise ProbeError(f"not a readable media file: {res.stderr.strip()[:300] or 'unknown error'}")
    data = json.loads(res.stdout or "{}")
    streams = data.get("streams", [])
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if a is None:
        raise ProbeError("no audio stream found")
    has_video = any(s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
                    for s in streams)
    try:
        dur = float(a.get("duration") or data.get("format", {}).get("duration") or 0)
    except ValueError:
        dur = 0.0
    return has_video, dur


def conform_audio(src, cache_root, cfg: ProjectConfig | None = None) -> ConformResult:
    cfg = cfg or ProjectConfig()
    require_tools()
    src = os.fspath(Path(src).resolve())
    cache_root = Path(cache_root)
    cache_root.mkdir(parents=True, exist_ok=True)
    _, dur = _audio_info(src)
    key = f"a-{fingerprint(src)[:32]}-{cfg.settings_hash()}"
    final = cache_root / key

    def load(d: Path):
        try:
            m = json.loads((d / "manifest.json").read_text())
            if m.get("complete") and all((d / f).is_file() and (d / f).stat().st_size > 0
                                         for f in ("conformed.wav", "sync_8k.wav")):
                return ConformResult(d, d / "conformed.wav", None, d / "sync_8k.wav", m, cache_hit=True)
        except (OSError, ValueError, KeyError):
            pass
        return None

    if final.exists():
        hit = load(final)
        if hit:
            return hit
        shutil.rmtree(final, ignore_errors=True)
    _ensure_space(cache_root, Path(src).stat().st_size)
    tmp = cache_root / f".tmp-{key}-{os.getpid()}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    try:
        timeout = max(300.0, dur * 10)
        wav, sync = tmp / "conformed.wav", tmp / "sync_8k.wav"
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", src, "-map", "0:a:0", "-vn",
               "-af", f"aresample={cfg.audio_rate}:async=1:first_pts=0", "-ar", str(cfg.audio_rate),
               "-ac", str(cfg.audio_channels), "-c:a", "pcm_s16le", str(wav)]
        cmd2 = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", str(wav), "-vn", "-ac", "1",
                "-ar", str(cfg.sync_rate), "-c:a", "pcm_s16le", str(sync)]
        try:
            _check(run(cmd, timeout), "audio conform")
            _check(run(cmd2, timeout), "sync audio")
        except ToolError as e:
            raise ConformError(str(e)) from None
        for f in (wav, sync):
            if not f.is_file() or f.stat().st_size == 0:
                raise ConformError(f"{f.name} was not produced")
        out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(wav)], 60)
        out_dur = float(out.stdout.strip() or 0)
        if abs(out_dur - dur) > 0.1:
            raise ConformError(f"duration changed too much: source {dur:.3f}s, output {out_dur:.3f}s")
        manifest = {"complete": True, "key": key, "kind": "audio", "source": src, "output_duration": out_dur,
                    "settings": {"audio_rate": cfg.audio_rate, "channels": cfg.audio_channels, "version": cfg.version},
                    "files": {"conformed": wav.name, "sync_audio": sync.name}}
        (tmp / "manifest.json").write_text(json.dumps(manifest, indent=2))
        try:
            os.rename(tmp, final)
        except OSError:
            if not final.exists():
                raise
            shutil.rmtree(tmp, ignore_errors=True)
        got = load(final)
        if got is None:
            raise ConformError("audio conform produced an incomplete cache entry")
        got.cache_hit = False
        return got
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def conform_for_audio(src, cache_root, cfg: ProjectConfig | None = None) -> ConformResult:
    """Conform a clip that will be used for its sound: with picture the normal way, without picture the audio way."""
    has_video, _ = _audio_info(os.fspath(src))
    return conform(src, cache_root, cfg) if has_video else conform_audio(src, cache_root, cfg)
