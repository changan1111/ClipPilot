"""Verify a finished file before it may go to playout.

One call, `verify()`, returns a list of named checks, each pass / warn / fail, plus the
measured numbers. Nothing here raises for a bad file: a bad file is a failed check.

Checks: readable, structure (frame rate, constant spacing, audio present and at 48 kHz),
duration against the plan, a full decode of video and audio (any decoder error fails),
decoded frame count, black frames, silence (dead air), loudness (EBU R128 integrated and
true peak) and clipping. Video and audio are decoded in parallel, once each.
"""
from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .config import ProjectConfig, RenderProfile, VerifyProfile, XDCAMProfile
from .probe import ProbeError, probe, timestamps_constant, video_timestamps
from .proc import Cancelled, ToolError, require_tools, run
from .timebase import FrameRate

PASS, WARN, FAIL = "pass", "warn", "fail"


@dataclass
class Check:
    name: str
    status: str          # pass, warn or fail
    detail: str


@dataclass
class VerifyResult:
    path: Path
    checks: list[Check] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return not any(c.status == FAIL for c in self.checks)

    @property
    def failures(self) -> list[Check]:
        return [c for c in self.checks if c.status == FAIL]

    @property
    def warnings(self) -> list[Check]:
        return [c for c in self.checks if c.status == WARN]

    def summary(self) -> str:
        if self.passed:
            w = len(self.warnings)
            return "PASSED" + (f" with {w} warning(s)" if w else "")
        return "FAILED: " + "; ".join(f"{c.name}: {c.detail}" for c in self.failures)

    def report(self, title: str = "") -> str:
        lines = [f"Verification: {self.summary().split(':')[0]}" + (f"  ({title})" if title else ""), ""]
        for c in self.checks:
            lines.append(f"  [{c.status.upper():<4}] {c.name:<10} {c.detail}")
        m = self.metrics
        if m.get("integrated_lufs") is not None:
            lines += ["", f"Loudness  : {m['integrated_lufs']:.1f} LUFS integrated, range {m['loudness_range']:.1f} LU, "
                          f"true peak {m['true_peak_db']:.1f} dBTP"]
        return "\n".join(lines) + "\n"


# --- parsing ffmpeg output ---------------------------------------------------

def _num(text: str) -> float:
    return float(text)          # float() understands "-inf"


def parse_loudness(text: str) -> dict | None:
    """Read the ebur128 summary block. Returns None if there is none."""
    i = text.rfind("Summary:")
    if i < 0:
        return None
    s = text[i:]

    def grab(label: str, unit: str):
        m = re.search(rf"^\s*{label}:\s+(-?inf|-?[0-9.]+)\s+{unit}", s, re.M)
        return _num(m.group(1)) if m else None

    out = {"integrated_lufs": grab("I", "LUFS"), "loudness_range": grab("LRA", "LU"),
           "true_peak_db": grab("Peak", "dBFS")}
    return out if out["integrated_lufs"] is not None else None


def parse_astats(text: str) -> dict:
    """Sample peak and how many samples sit at it, from the 'Overall' block."""
    marks = list(re.finditer(r"\[info\] Overall\s*$", text, re.M))
    if not marks:
        return {}
    rest = text[marks[-1].end():]
    pk = re.search(r"Peak level dB:\s*(-?inf|-?[0-9.]+)", rest)
    cnt = re.search(r"Peak count:\s*([0-9.]+)", rest)
    return {"sample_peak_db": _num(pk.group(1)) if pk else None,
            "peak_count": int(float(cnt.group(1))) if cnt else None}


def parse_intervals(text: str, kind: str, duration: float) -> list[tuple[float, float]]:
    if kind == "black":
        return [(float(a), float(b)) for a, b in
                re.findall(r"black_start:([0-9.]+)\s+black_end:([0-9.]+)", text)]
    starts = [float(x) for x in re.findall(r"silence_start:\s*(-?[0-9.]+)", text)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", text)]
    if len(starts) == len(ends) + 1:          # silence runs to the end of the file
        ends.append(duration)
    return [(max(0.0, a), b) for a, b in zip(starts, ends)]


def decode_errors(text: str) -> list[str]:
    return [m.strip() for m in re.findall(r"\[(?:error|fatal)\]\s*(.*)", text)]


# --- the two decode passes ---------------------------------------------------

def _ffmpeg_pass(args: list[str], timeout: float, cancel) -> str:
    base = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "level+info", "-i"]
    res = run(base + args, timeout, cancel=cancel)
    if res.returncode != 0 and "fps_mode" in res.stderr:          # older ffmpeg: use -vsync 0
        res = run(base + _old_vsync(args), timeout, cancel=cancel)
    if res.returncode != 0:
        raise ToolError(res.stderr.strip()[-300:] or f"ffmpeg exited with {res.returncode}")
    return res.stderr


def _old_vsync(args: list[str]) -> list[str]:
    out, i = [], 0
    while i < len(args):
        if args[i] == "-fps_mode":
            out += ["-vsync", "0"]
            i += 2
        else:
            out.append(args[i])
            i += 1
    return out


def _video_pass(path: Path, v: VerifyProfile, timeout: float, cancel) -> dict:
    text = _ffmpeg_pass([str(path), "-map", "0:v:0", "-an", "-vf",
                         f"blackdetect=d=0.1:pic_th={v.black_pixel_threshold}",
                         "-fps_mode", "passthrough", "-f", "null", "-"], timeout, cancel)
    frames = re.findall(r"frame=\s*(\d+)", text)
    return {"errors": decode_errors(text), "black": parse_intervals(text, "black", 0.0),
            "decoded_frames": int(frames[-1]) if frames else None}


def _audio_pass(path: Path, v: VerifyProfile, duration: float, timeout: float, cancel, listen: str | None = None) -> dict:
    """`listen`: a filter_complex chain that mixes the file's tracks the way they are heard (broadcast files keep one
    mono channel per stream); without it the first audio stream is measured."""
    chain = f"ebur128=peak=true:framelog=quiet,silencedetect=n={v.silence_db}dB:d=0.5,astats=metadata=0"
    if listen:
        args = [str(path), "-filter_complex", f"{listen},{chain}[out]", "-map", "[out]"]
    else:
        args = [str(path), "-map", "0:a:0", "-af", chain]
    text = _ffmpeg_pass(args + ["-f", "null", "-"], timeout, cancel)
    return {"errors": decode_errors(text), "loudness": parse_loudness(text),
            "silence": parse_intervals(text, "silence", duration), "astats": parse_astats(text)}


# --- the checks --------------------------------------------------------------

def verify(path, expected_frames: int | None = None, cfg: ProjectConfig | None = None,
           profile: RenderProfile | None = None, rules: VerifyProfile | None = None,
           cancel: threading.Event | None = None, xdcam: XDCAMProfile | None = None) -> VerifyResult:
    """Check `path`. `expected_frames` is the planned length (EDL.total_frames), if known.
    With `xdcam`, the file must also match that broadcast spec (codec, picture, fields, rate, audio, container)."""
    cfg, prof, v = cfg or ProjectConfig(), profile or RenderProfile(), rules or VerifyProfile()
    require_tools()
    path = Path(path)
    fr = FrameRate(cfg.fps)
    res = VerifyResult(path)
    add = lambda name, status, detail: res.checks.append(Check(name, status, detail))
    tc = lambda sec: fr.format_timecode(fr.seconds_to_frames(sec, "round"))

    # 1. readable
    try:
        info = probe(path)
        ts = video_timestamps(path)
    except (ProbeError, ToolError) as e:
        if isinstance(e, Cancelled):
            raise
        add("readable", FAIL, str(e))
        return res
    add("readable", PASS, f"{info.video.codec} {info.video.width}x{info.video.height}"
        + (f", {info.audio.codec}" if info.audio else ", no audio"))
    res.metrics.update(frames=len(ts), duration=info.duration)

    # 2. structure
    if xdcam is not None:
        from .xdcam import check_spec
        res.checks.extend(check_spec(path, xdcam))
    bad = []
    if info.video.r_frame_rate != cfg.fps:
        bad.append(f"frame rate is {info.video.r_frame_rate}, expected {cfg.fps}")
    if not timestamps_constant(ts):
        bad.append("frame spacing is not constant")
    if info.audio is None:
        bad.append("no audio stream")
    elif info.audio.sample_rate != prof.sample_rate:
        bad.append(f"audio is {info.audio.sample_rate} Hz, expected {prof.sample_rate}")
    elif xdcam is None and info.audio.channels != cfg.audio_channels:
        add("channels", WARN, f"audio has {info.audio.channels} channel(s), house format is {cfg.audio_channels}")
    add("structure", FAIL if bad else PASS, "; ".join(bad) or f"{cfg.fps_arg} fps constant, {prof.sample_rate} Hz audio")

    # 3. length against the plan, and audio against video
    vlen = float(fr.frames_to_seconds(len(ts)))
    if expected_frames is not None:
        ok = len(ts) == expected_frames
        add("length", PASS if ok else FAIL,
            f"{len(ts)} frames ({tc(vlen)})" if ok else
            f"{len(ts)} frames but the plan has {expected_frames} ({len(ts) - expected_frames:+d})")
    else:
        add("length", PASS, f"{len(ts)} frames ({tc(vlen)}); no plan given to compare with")
    if info.audio is not None:
        alen = info.audio.duration or info.duration
        tol = v.av_tolerance_frames * float(fr.frame_duration)
        ok = abs(alen - vlen) <= tol
        add("av length", PASS if ok else FAIL, f"audio {alen:.3f}s, video {vlen:.3f}s"
            + ("" if ok else f", differ by more than {v.av_tolerance_frames} frames"))

    # 4. full decode, video and audio in parallel
    timeout = max(120.0, info.duration * 4)
    cancel = cancel or threading.Event()
    listen = None
    if xdcam is not None:
        from .xdcam import XDCAMError, measure_chain
        try:
            listen = measure_chain(xdcam)
        except XDCAMError as e:
            add("xdcam audio", FAIL, str(e))
    jobs = {"video": lambda: _video_pass(path, v, timeout, cancel)}
    if xdcam is not None and any(c.name == "xdcam audio" and c.status == FAIL for c in res.checks):
        pass                                   # the tracks are not as the spec says: already failed, nothing to listen to
    elif info.audio is not None:
        jobs["audio"] = lambda: _audio_pass(path, v, info.duration, timeout, cancel, listen)
    out, failed = {}, {}
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futs = {k: pool.submit(fn) for k, fn in jobs.items()}
        for k, f in futs.items():
            try:
                out[k] = f.result()
            except Cancelled:
                cancel.set()
                raise
            except ToolError as e:
                failed[k] = str(e)
    for k, msg in failed.items():
        add("decode", FAIL, f"{k} could not be fully decoded: {msg}")
    errs = [f"{k}: {e}" for k, r in out.items() for e in r["errors"]]
    if errs:
        add("decode", FAIL, f"{len(errs)} decoder error(s), first: {errs[0]}")
    elif not failed:
        add("decode", PASS, "video and audio decode cleanly end to end")

    vid = out.get("video")
    if vid:
        n = vid["decoded_frames"]
        if n is not None and n != len(ts):
            add("frames", FAIL, f"decoded {n} frames but the file holds {len(ts)}")
        long_black = [(a, b) for a, b in vid["black"] if b - a >= v.max_black_seconds]
        res.metrics["black"] = vid["black"]
        if long_black:
            add("black", FAIL, f"{len(long_black)} black run(s) of {v.max_black_seconds:g}s or more: "
                + ", ".join(f"{tc(a)} to {tc(b)}" for a, b in long_black[:5]))
        else:
            add("black", PASS, "no black frames of concern")

    aud = out.get("audio")
    if aud:
        long_sil = [(a, b) for a, b in aud["silence"] if b - a >= v.max_silence_seconds]
        res.metrics["silence"] = aud["silence"]
        if long_sil:
            add("silence", FAIL, f"{len(long_sil)} silent gap(s) of {v.max_silence_seconds:g}s or more: "
                + ", ".join(f"{tc(a)} to {tc(b)}" for a, b in long_sil[:5]))
        else:
            add("silence", PASS, "no dead air")
        L = aud["loudness"]
        sev = FAIL if v.loudness_severity == "fail" else WARN
        if L is None:
            add("loudness", sev, "could not be measured")
        else:
            res.metrics.update(L)
            i, tp = L["integrated_lufs"], L["true_peak_db"]
            problems = []
            if i <= -69.9:
                problems.append("no measurable programme audio")
            elif abs(i - v.target_lufs) > v.loudness_tolerance:
                problems.append(f"{i:.1f} LUFS is outside {v.target_lufs:g} ± {v.loudness_tolerance:g}")
            if tp is not None and tp > v.max_true_peak_db:
                problems.append(f"true peak {tp:.1f} dBTP is above {v.max_true_peak_db:g}")
            add("loudness", sev if problems else PASS,
                "; ".join(problems) or f"{i:.1f} LUFS, true peak {tp:.1f} dBTP")
        a = aud["astats"]
        res.metrics.update(a)
        pk, cnt = a.get("sample_peak_db"), a.get("peak_count")
        if pk is not None and cnt is not None and pk >= v.clip_peak_db and cnt >= v.clip_min_samples:
            add("clipping", FAIL, f"{cnt} samples at {pk:.2f} dBFS")
        else:
            add("clipping", PASS, "no clipping")
    return res
