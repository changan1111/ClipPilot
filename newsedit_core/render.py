"""Render an edit list to a finished file.

Video: cut into pieces, encoded in parallel from the conformed masters with
identical settings (closed GOP), then joined without re-encoding.
Audio: built once for the whole programme from sample-exact cuts, with a tiny
fade at each cut, and encoded exactly once in the final pass.
The result is checked before it is put in place (frame count, spacing, audio length).

Smart render (RenderProfile.smart): whole GOPs that the edit leaves untouched are stream-copied from the
conformed master; only the partial GOPs at each cut are re-encoded, with the master's own encoder recipe so
that every piece carries identical H.264 parameter sets. Anything that does not hold (different GOP size,
open GOPs, parameter sets that differ, output that does not decode cleanly) falls back to the normal full
render, and the QC report says why.
"""
from __future__ import annotations

import bisect
import hashlib
import os
import shutil
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from pathlib import Path

from .config import ProjectConfig, RenderProfile
from .plan import EDL, PlanError
from .probe import ProbeError, probe, timestamps_constant, video_timestamps
from .proc import Cancelled, ToolError, require_tools, run
from .timebase import FrameRate


class RenderError(RuntimeError):
    pass


@dataclass
class RenderResult:
    output: Path
    report_path: Path
    planned_frames: int
    actual_frames: int
    chunks: int
    seconds: float
    report: str
    copied_frames: int = 0        # frames taken from the masters without re-encoding (smart render)
    smart_note: str = ""          # why smart render was not used, if it was asked for


@dataclass(frozen=True)
class Chunk:
    index: int
    source: str
    in_frame: int
    length: int
    mode: str = "encode"          # "encode" or "copy" (stream copy of whole GOPs)


class RenderPlanError(RenderError, PlanError):
    """The edit list does not fit the real media. Still a RenderError, but retrying cannot help."""


class _SmartFallback(Exception):
    """Smart render cannot be used safely; do a normal render instead. Never shown as an error."""


def make_chunks(edl: EDL, chunk_frames: int) -> list[Chunk]:
    """Split segments into pieces of at most chunk_frames, in programme order."""
    chunks = []
    for seg in edl.segments:
        pos = seg.in_frame
        while pos < seg.out_frame:
            n = min(chunk_frames, seg.out_frame - pos)
            chunks.append(Chunk(len(chunks), seg.source, pos, n))
            pos += n
    return chunks


# --- smart render -----------------------------------------------------------------

def keyframe_frames(path) -> tuple[list[int], int]:
    """(display-order frame numbers of the keyframes, number of video frames) of a master."""
    res = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,flags",
               "-of", "csv=p=0", str(path)], 600)
    if res.returncode != 0:
        raise _SmartFallback(f"could not read the packets of {Path(path).name}")
    rows = []
    for line in res.stdout.splitlines():
        parts = line.strip().split(",")
        if len(parts) < 2:
            continue
        try:
            rows.append((float(parts[0]), parts[1]))
        except ValueError:
            raise _SmartFallback(f"{Path(path).name} has packets without timestamps") from None
    rows.sort(key=lambda r: r[0])
    return [i for i, (_, flags) in enumerate(rows) if "K" in flags], len(rows)


def stream_params(path) -> dict:
    """H.264 parameter sets of the first picture, and whether the encoder says it used closed GOPs."""
    res = run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v:0", "-c:v", "copy",
               "-bsf:v", "h264_mp4toannexb", "-frames:v", "1", "-f", "h264", "-"], 120, text=False)
    data = res.stdout
    if res.returncode != 0 or not data:
        raise _SmartFallback(f"could not read the stream parameters of {Path(path).name}")
    starts = [k for k in range(len(data) - 3) if data[k:k + 3] == b"\x00\x00\x01"]
    nals = [data[a + 3:b].rstrip(b"\x00") for a, b in zip(starts, starts[1:] + [len(data)])]
    by_type = lambda t: sorted(n for n in nals if n and n[0] & 31 == t)
    return {"sps": by_type(7), "pps": by_type(8), "closed_gop": any(b"open_gop=0" in n for n in by_type(6))}


def make_smart_chunks(edl: EDL, prof: RenderProfile, keyframes: dict[str, list[int]],
                      source_frames: dict[str, int]) -> list[Chunk]:
    """Pieces in programme order: whole GOPs are 'copy', the partial GOPs around cuts are 'encode'.

    A copy run goes from the first keyframe at or after the segment start to the last keyframe at or before
    its end (or to the end of the master). Runs shorter than prof.smart_min_copy_frames are encoded instead.
    """
    chunks: list[Chunk] = []

    def encode(src, a, b):
        pos = a
        while pos < b:
            n = min(prof.chunk_frames, b - pos)
            chunks.append(Chunk(len(chunks), src, pos, n))
            pos += n

    for seg in edl.segments:
        kf = keyframes[seg.source]
        i = bisect.bisect_left(kf, seg.in_frame)
        k1 = kf[i] if i < len(kf) else None
        if seg.out_frame >= source_frames[seg.source]:
            k2 = source_frames[seg.source]
        else:
            j = bisect.bisect_right(kf, seg.out_frame) - 1
            k2 = kf[j] if j >= 0 else None
        if k1 is None or k2 is None or k2 - k1 < max(1, prof.smart_min_copy_frames):
            encode(seg.source, seg.in_frame, seg.out_frame)
            continue
        encode(seg.source, seg.in_frame, k1)
        chunks.append(Chunk(len(chunks), seg.source, k1, k2 - k1, "copy"))
        encode(seg.source, k2, seg.out_frame)
    return chunks


def _plan_smart(edl: EDL, paths: dict, frames: dict, cfg: ProjectConfig, prof: RenderProfile):
    """Decide the pieces for a smart render, or raise _SmartFallback with the reason."""
    if prof.gop != cfg.gop:
        raise _SmartFallback(f"render GOP is {prof.gop} but the masters use {cfg.gop}")
    keyframes = {}
    for sid, path in paths.items():
        kf, n = keyframe_frames(path)
        if not kf or kf[0] != 0:
            raise _SmartFallback(f"source {sid!r} does not start on a keyframe")
        if n != frames[sid]:
            raise _SmartFallback(f"source {sid!r} has {n} packets but {frames[sid]} frames by duration")
        if max(b - a for a, b in zip(kf + [n], kf[1:] + [n])) > cfg.gop:
            raise _SmartFallback(f"source {sid!r} has keyframes further apart than {cfg.gop} frames")
        if not stream_params(path)["closed_gop"]:
            raise _SmartFallback(f"cannot confirm that source {sid!r} uses closed GOPs")
        keyframes[sid] = kf
    chunks = make_smart_chunks(edl, prof, keyframes, frames)
    if not any(c.mode == "copy" for c in chunks):
        raise _SmartFallback("no run of whole GOPs is long enough to copy")
    # boundary pieces must be encoded exactly like the masters, or their parameter sets will not match
    return chunks, replace(prof, preset=cfg.preset)


def _check_same_params(chunks, piece) -> None:
    """Pieces are joined by stream copy, so every piece must carry identical SPS/PPS."""
    ref = None
    for c in chunks:
        p = stream_params(piece(c))
        key = (p["sps"], p["pps"])
        if ref is None:
            ref = key
        elif key != ref:
            raise _SmartFallback(f"piece {c.index + 1} ({c.mode}) has different stream parameters from the first piece")


def _check_decodes(path: Path, seconds: float) -> None:
    res = run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v:0", "-f", "null", "-"],
              max(300.0, seconds * 10))
    if res.returncode != 0 or res.stderr.strip():
        raise _SmartFallback(f"the joined video does not decode cleanly: {res.stderr.strip()[:200]}")


def _source_path(edl: EDL, source_id: str, cache_root: Path) -> Path:
    key = edl.sources[source_id]["key"]
    p = cache_root / key / ("conformed.wav" if edl.sources[source_id].get("kind") == "audio" else "conformed.mov")
    if not p.is_file():
        raise RenderError(f"conformed master for source {source_id!r} is missing ({p}). "
                          "Run conform again for that clip.")
    return p


def _audio_seconds(path) -> float:
    res = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], 60)
    try:
        return float(res.stdout.strip())
    except ValueError:
        raise RenderError(f"cannot read the length of {path}") from None


def master_frames(path, fr: FrameRate) -> int:
    """Number of video frames in a conformed master."""
    info = probe(path)
    return fr.seconds_to_frames(min(info.video.duration or info.duration, info.duration), "round")


def _decimal(x) -> str:
    return f"{float(x):.9f}"


def _chunk_cmd(src: Path, c: Chunk, out: Path, fr: FrameRate, cfg: ProjectConfig,
               prof: RenderProfile, threads: int, pfile: Path | None = None) -> list[str]:
    # Seek half a frame BEFORE the first wanted frame: exact at any frame rate.
    ss = max(0.0, float(fr.frames_to_seconds(c.in_frame) - fr.frame_duration / 2)) if c.in_frame else 0.0
    watch = ["-progress", str(pfile), "-nostats"] if pfile else []
    return ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", *watch,
            "-ss", _decimal(ss), "-i", str(src), "-frames:v", str(c.length), "-an",
            "-vf", "setpts=PTS-STARTPTS", "-r", cfg.fps_arg,
            "-c:v", "libx264", "-preset", prof.preset, "-crf", str(prof.crf),
            "-g", str(prof.gop), "-keyint_min", str(prof.gop), "-sc_threshold", "0",
            "-x264-params", "open-gop=0", "-pix_fmt", "yuv420p", "-threads", str(threads),
            "-video_track_timescale", str(cfg.fps.numerator * (1000 if cfg.fps.denominator == 1 else 1)),
            str(out)]


def _copy_cmd(src: Path, c: Chunk, out: Path, fr: FrameRate, cfg: ProjectConfig, pfile: Path | None = None) -> list[str]:
    """Stream-copy whole GOPs. The seek is exactly on the keyframe (to the microsecond), never after it."""
    watch = ["-progress", str(pfile), "-nostats"] if pfile else []
    seek = []
    if c.in_frame:
        us = round(fr.frames_to_seconds(c.in_frame) * 1_000_000)
        seek = ["-ss", f"{us // 1_000_000}.{us % 1_000_000:06d}"]
    return ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", *watch, *seek, "-i", str(src),
            "-frames:v", str(c.length), "-an", "-c:v", "copy",
            "-video_track_timescale", str(cfg.fps.numerator * (1000 if cfg.fps.denominator == 1 else 1)),
            str(out)]


def _audio_graph(edl: EDL, source_index: dict[str, int], prof: RenderProfile) -> str:
    """ffmpeg filter script: sample-exact cuts, micro-fades, one concatenation."""
    fr, sr = edl.frame_rate, prof.sample_rate
    fade = prof.audio_fade_ms / 1000.0
    parts, labels, out_pos = [], [], 0
    for k, s in enumerate(edl.segments):
        n = fr.frames_to_samples(out_pos + s.length, sr) - fr.frames_to_samples(out_pos, sr)
        start = fr.frames_to_samples(s.in_frame, sr) + s.audio_shift_samples
        f = f"[{source_index[s.sound]}:a]atrim=start_sample={start}:end_sample={start + n},asetpts=PTS-STARTPTS"
        seconds = n / sr
        if fade > 0 and seconds >= 4 * fade:
            f += f",afade=t=in:st=0:d={fade:.6f},afade=t=out:st={seconds - fade:.6f}:d={fade:.6f}"
        parts.append(f + f"[a{k}]")
        labels.append(f"[a{k}]")
        out_pos += s.length
    parts.append("".join(labels) + f"concat=n={len(labels)}:v=0:a=1[aout]")
    return ";\n".join(parts)


def _loudnorm(prof: RenderProfile, m: dict | None = None) -> str:
    f = f"loudnorm=I={prof.loudness_target:g}:TP={prof.loudness_peak:g}:LRA={prof.loudness_lra:g}"
    if m:
        f += (f":measured_I={m['input_i']}:measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}"
              f":measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
    return f + ":print_format=json"


def _parse_loudnorm(stderr: str) -> dict | None:
    """The JSON block loudnorm prints at the end. None when it is missing or holds a value that is not a number (silence = -inf)."""
    import json
    import math as _m
    i, j = (stderr or "").rfind("{"), (stderr or "").rfind("}")
    if i < 0 or j < i:
        return None
    try:
        d = json.loads(stderr[i:j + 1])
        for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset"):
            if not _m.isfinite(float(d[k])):
                return None
        return d
    except (ValueError, KeyError, TypeError):
        return None


def _report(edl: EDL, chunks, planned, actual, seconds, workers, prof, cfg, out_info, note: str = "", loud: str = "") -> str:
    fr = edl.frame_rate
    lines = [f"QC report: {edl.title}", "",
             f"Planned frames : {planned}  ({fr.format_timecode(planned)})",
             f"Actual frames  : {actual}  ({fr.format_timecode(actual)})",
             f"Difference     : {actual - planned} frames",
             f"Frame rate     : {cfg.fps_arg}", f"Audio          : {out_info['rate']} Hz, {out_info['channels']} ch",
             f"Video pieces   : {len(chunks)} ({sum(c.mode == 'encode' for c in chunks)} encoded by {workers} worker(s), "
             f"{sum(c.mode == 'copy' for c in chunks)} copied)",
             f"Encode         : x264 {prof.preset} crf {prof.crf}, GOP {prof.gop} closed; AAC {prof.audio_bitrate}",
             f"Render time    : {seconds:.1f} s"]
    if loud:
        lines.insert(7, f"Loudness       : {loud}")
    copied = sum(c.length for c in chunks if c.mode == "copy")
    if copied:
        lines.append(f"Smart render   : {copied} of {planned} frames copied without re-encoding "
                     f"({100 * copied / max(planned, 1):.0f}%), {planned - copied} re-encoded")
    elif note:
        lines.append(f"Smart render   : {note}")
    lines += ["", "Programme:"]
    pos = 0
    for i, s in enumerate(edl.segments, 1):
        lines.append(f"  {i:>3}. programme {fr.format_timecode(pos)}  <-  {s.source} "
                     f"{fr.format_timecode(s.in_frame)} to {fr.format_timecode(s.out_frame)} "
                     f"({s.length} frames, audio shift {s.audio_shift_samples} samples"
                     + (f", sound from {s.audio_source}" if s.audio_source else "") + ")")
        pos += s.length
    return "\n".join(lines) + "\n"


def _piece_name(edl: EDL, c: Chunk, cfg: ProjectConfig, prof: RenderProfile) -> str:
    """Name that identifies exactly what a piece contains, so a kept piece is only reused when it still matches."""
    ident = f"{edl.sources[c.source]['key']}|{c.in_frame}|{c.length}|{cfg.settings_hash()}|{prof.crf}|{prof.preset}|{prof.gop}"
    if c.mode != "encode":                    # keeps the names of ordinary pieces unchanged
        ident += f"|{c.mode}"
    return f"piece_{c.index:05d}_{hashlib.sha256(ident.encode()).hexdigest()[:10]}.mp4"


def render(edl: EDL, cache_root, out_path, cfg: ProjectConfig | None = None,
           profile: RenderProfile | None = None, progress=None,
           cancel: threading.Event | None = None, work_dir=None) -> RenderResult:
    """Render `edl` to `out_path`. `progress(stage, done, total)` is called as work finishes.

    `work_dir`: keep finished video pieces there. After a crash, cancel or failure the next call with the
    same work_dir re-encodes only the pieces that are missing. It is removed after a successful render.

    With `profile.smart` the render tries the smart path first and quietly falls back to a normal render
    if it cannot be done safely (the reason is in RenderResult.smart_note and the QC report)."""
    cfg, prof = cfg or ProjectConfig(), profile or RenderProfile()
    note = ""
    if prof.smart:
        try:
            return _render(edl, cache_root, out_path, cfg, prof, progress, cancel, work_dir, True, "")
        except _SmartFallback as e:
            note = f"not used ({e}); rendered normally"
    return _render(edl, cache_root, out_path, cfg, prof, progress, cancel, work_dir, False, note)


def _render(edl: EDL, cache_root, out_path, cfg: ProjectConfig, prof: RenderProfile, progress, cancel,
            work_dir, smart: bool, note: str) -> RenderResult:
    require_tools()
    cache_root, out_path = Path(cache_root), Path(out_path)
    fr = FrameRate(cfg.fps)
    if edl.fps != cfg.fps:
        raise RenderError(f"edit list is {edl.fps} fps but the project is {cfg.fps} fps")
    started = time.monotonic()

    # 1. check the plan against the real masters
    video_ids = {s.source for s in edl.segments}
    paths = {sid: _source_path(edl, sid, cache_root) for sid in video_ids | {s.sound for s in edl.segments}}
    frames, samples = {}, {}
    for sid, p in paths.items():
        if edl.sources[sid].get("kind") == "audio":
            samples[sid] = int(round(_audio_seconds(p) * prof.sample_rate))
            continue
        info = probe(p)
        frames[sid] = master_frames(p, fr)
        samples[sid] = int(round((info.audio.duration or info.duration) * prof.sample_rate)) if info.audio else 0
    try:
        edl.validate(frames, samples, prof.sample_rate)
    except PlanError as e:
        raise RenderPlanError(str(e)) from None

    out_path.parent.mkdir(parents=True, exist_ok=True)
    if work_dir is not None:
        work = Path(work_dir)
        work.mkdir(parents=True, exist_ok=True)
    else:
        work = Path(tempfile.mkdtemp(prefix=".render-", dir=out_path.parent))
    # Our own stop signal: a failing piece stops its siblings without touching the caller's event.
    caller_cancel, cancel, finished = cancel or threading.Event(), threading.Event(), threading.Event()

    def relay():
        while not finished.is_set():
            if caller_cancel.wait(0.1):
                cancel.set()
                return
    threading.Thread(target=relay, daemon=True).start()
    succeeded = False
    try:
        # 2. video pieces in parallel
        if smart:
            chunks, prof = _plan_smart(edl, {k: v for k, v in paths.items() if k in video_ids}, frames, cfg, prof)
        else:
            chunks = make_chunks(edl, prof.chunk_frames)
        workers = max(1, min(prof.workers or (os.cpu_count() or 2) // 2 or 1, len(chunks)))
        threads = max(1, (os.cpu_count() or 2) // workers)
        piece = lambda c: work / _piece_name(edl, c, cfg, prof)
        timeout = max(300.0, prof.chunk_frames / float(fr.fps) * 20)

        def encode(c: Chunk) -> int:
            if cancel.is_set():
                raise Cancelled("cancelled")
            if piece(c).is_file():                       # kept from an earlier run
                return c.index
            tmp = piece(c).with_suffix(".tmp.mp4")
            pf = work / f"progress_{c.index:05d}.txt"
            cmd = (_copy_cmd(paths[c.source], c, tmp, fr, cfg, pf) if c.mode == "copy"
                   else _chunk_cmd(paths[c.source], c, tmp, fr, cfg, prof, threads, pf))
            r = run(cmd, timeout, cancel=cancel, stall_file=pf, stall_timeout=prof.stall_seconds or None)
            pf.unlink(missing_ok=True)
            if r.returncode != 0 or not tmp.is_file():
                tmp.unlink(missing_ok=True)
                raise RenderError(f"video piece {c.index + 1} failed: {r.stderr.strip()[-400:]}")
            os.replace(tmp, piece(c))
            return c.index

        done = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(encode, c) for c in chunks]
            try:
                for f in as_completed(futures):
                    f.result()
                    done += 1
                    if progress:
                        progress("video", done, len(chunks))
            except BaseException:
                cancel.set()                       # stop the other pieces
                for f in futures:
                    f.cancel()
                raise

        if smart:
            _check_same_params(chunks, piece)

        # 3. join video without re-encoding; build and encode audio once
        listing = work / "pieces.txt"
        listing.write_text("".join(f"file '{piece(c).name}'\n" for c in chunks))
        ids = sorted(paths)
        index = {sid: i + 1 for i, sid in enumerate(ids)}           # input 0 is the video list
        graph = work / "audio.filter"
        staged = work / ("final" + (out_path.suffix or ".mp4"))
        jprog = work / "progress_join.txt"

        def base(level: str) -> list[str]:
            c = ["ffmpeg", "-nostdin", "-hide_banner", "-v", level, "-y", "-progress", str(jprog), "-nostats",
                 "-f", "concat", "-safe", "0", "-i", str(listing)]
            for sid in ids:
                c += ["-i", str(paths[sid])]
            return c
        timeout = max(300.0, edl.total_frames / float(fr.fps) * 10)

        def run_graph(text: str, tail: list[str], level: str = "error"):
            graph.write_text(text)
            # FFmpeg 7+ reads a graph file with -/filter_complex; -filter_complex_script is gone in 8.0
            # but is the only spelling older builds know. Try the new one, fall back on "unknown option".
            for flag in ("-/filter_complex", "-filter_complex_script"):
                res = run(base(level) + [flag, str(graph)] + tail, timeout, cancel=cancel,
                          stall_file=jprog, stall_timeout=prof.stall_seconds or None)
                err = (res.stderr or "")
                if res.returncode == 0 or not ("Unrecognized option" in err or "Option not found" in err):
                    break
            return res

        graph_text = _audio_graph(edl, index, prof)
        amap, loud_note = "[aout]", ""
        if prof.loudness_target is not None:
            # Two passes: measure the finished programme, then apply one fixed gain (linear, no compression while the
            # loudness range allows). Any failure here leaves the audio as it was and says so in the report.
            try:
                r1 = run_graph(graph_text + f";[aout]{_loudnorm(prof)}[lm]", ["-map", "[lm]", "-f", "null", "-"], "info")
                m = _parse_loudnorm(r1.stderr) if r1.returncode == 0 else None
                if m is None:
                    loud_note = "not applied (the loudness could not be measured; silent audio?)"
                else:
                    graph_text += f";[aout]{_loudnorm(prof, m)},aresample={prof.sample_rate}[aloud]"
                    amap = "[aloud]"
                    loud_note = (f"{float(m['input_i']):.1f} LUFS -> {prof.loudness_target:g} LUFS "
                                 f"(true peak {float(m['input_tp']):.1f} -> at most {prof.loudness_peak:g} dBTP)")
            except Cancelled:
                raise
            except ToolError as e:
                loud_note = f"not applied ({str(e)[:120]})"
        tail = ["-map", "0:v:0", "-map", amap,
                "-c:v", "copy", "-c:a", "aac", "-b:a", prof.audio_bitrate,
                "-ar", str(prof.sample_rate), "-movflags", "+faststart", str(staged)]
        r = run_graph(graph_text, tail)
        if r.returncode != 0 and amap != "[aout]":                    # the loudness pass failed: join with the audio unchanged
            loud_note = f"not applied (the second pass failed: {(r.stderr or '').strip()[-120:]})"
            amap = "[aout]"
            graph_text = _audio_graph(edl, index, prof)
            tail[3] = "[aout]"
            r = run_graph(graph_text, tail)
        if r.returncode != 0 or not staged.is_file():
            raise RenderError(f"joining failed: {r.stderr.strip()[-500:]}")
        if progress:
            progress("join", 1, 1)

        # 4. check before putting it in place
        out_info = _check_output(staged, edl, cfg, prof)
        if smart:
            _check_decodes(staged, edl.total_frames / float(fr.fps))
        seconds = time.monotonic() - started
        report = _report(edl, chunks, edl.total_frames, out_info["frames"], seconds, workers, prof, cfg, out_info, note, loud_note)
        os.replace(staged, out_path)
        report_path = out_path.with_suffix(".qc.txt")
        report_path.write_text(report)
        succeeded = True
        return RenderResult(out_path, report_path, edl.total_frames, out_info["frames"],
                            len(chunks), seconds, report,
                            sum(c.length for c in chunks if c.mode == "copy"), note)
    except Cancelled:
        raise RenderError("render cancelled") from None
    except ToolError as e:
        raise RenderError(str(e)) from None
    finally:
        finished.set()
        staged_name = work / ("final" + (out_path.suffix or ".mp4"))
        if work_dir is None or succeeded:
            shutil.rmtree(work, ignore_errors=True)
        else:                                        # keep finished pieces, drop partial leftovers
            for p in list(work.glob("*.tmp.mp4")) + [staged_name]:
                p.unlink(missing_ok=True)


def _check_output(path: Path, edl: EDL, cfg: ProjectConfig, prof: RenderProfile) -> dict:
    fr = FrameRate(cfg.fps)
    try:
        info = probe(path)
        ts = video_timestamps(path)
    except (ProbeError, ToolError) as e:
        raise RenderError(f"the rendered file could not be read back: {e}") from None
    planned = edl.total_frames
    if len(ts) != planned:
        raise RenderError(f"rendered {len(ts)} frames but the plan has {planned}")
    if not timestamps_constant(ts):
        raise RenderError("rendered frame spacing is not constant")
    if info.video.r_frame_rate != cfg.fps:
        raise RenderError(f"rendered frame rate is {info.video.r_frame_rate}, expected {cfg.fps}")
    if info.audio is None or info.audio.sample_rate != prof.sample_rate:
        raise RenderError("rendered audio is missing or at the wrong sample rate")
    vlen = float(fr.frames_to_seconds(planned))
    alen = info.audio.duration or info.duration
    if abs(alen - vlen) > 2 * float(fr.frame_duration):
        raise RenderError(f"audio is {alen:.3f}s but video is {vlen:.3f}s")
    return {"frames": len(ts), "rate": info.audio.sample_rate, "channels": info.audio.channels}
