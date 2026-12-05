"""XDCAM HD422 delivery: turn a finished programme into the broadcast file, and check it against the spec.

`to_xdcam()` encodes MPEG-2 4:2:2 at 50 Mbps, 1080i25 top field first, PCM 48 kHz, into MXF. It writes to a
temporary name and renames only when the encode finished, so a half-written file never looks finished.
`check_spec()` reads the real stream parameters with ffprobe and returns named checks. `verify()` and `deliver()`
use it when given an XDCAMProfile, so a file that is not to spec can never reach playout.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from .config import ProjectConfig, XDCAMProfile
from .probe import probe, video_timestamps
from .proc import Cancelled, ToolError, require_tools, run

PASS, WARN, FAIL = "pass", "warn", "fail"


class XDCAMError(RuntimeError):
    pass


@dataclass
class XDCAMResult:
    path: Path
    frames: int
    seconds: float
    command: list


AUDIO_MODES = ("pcr", "mcr")


def _check_audio(x: XDCAMProfile) -> None:
    if x.audio_mode not in AUDIO_MODES:
        raise XDCAMError(f"audio_mode must be one of {', '.join(AUDIO_MODES)}, not {x.audio_mode!r}")
    need = 2 if x.audio_mode == "pcr" else 1
    if x.audio_tracks < need:
        raise XDCAMError(f"audio_mode {x.audio_mode!r} needs at least {need} audio track(s), got {x.audio_tracks}")


def audio_graph(x: XDCAMProfile) -> tuple[str, list[str]]:
    """filter_complex that turns the stereo programme into `audio_tracks` mono tracks, and their output labels.
    pcr: track 1 = left, track 2 = right. mcr: track 1 = (left + right) / 2. All other tracks are silent."""
    _check_audio(x)
    n = x.audio_tracks
    parts = [f"[0:a:0]aresample={x.audio_rate},aformat=channel_layouts=stereo,asplit={n}" + "".join(f"[s{i}]" for i in range(n))]
    for i in range(n):
        if x.audio_mode == "pcr" and i < 2:
            expr = f"c0=c{i}"
        elif x.audio_mode == "mcr" and i == 0:
            expr = "c0=0.5*c0+0.5*c1"
        else:
            expr = "c0=0*c0"
        parts.append(f"[s{i}]pan=mono|{expr}[a{i}]")
    return ";".join(parts), [f"[a{i}]" for i in range(n)]


def measure_chain(x: XDCAMProfile) -> str:
    """How verify listens to the delivered file: the way the programme will actually be heard.
    pcr: tracks 1 and 2 as left and right. mcr: track 1 played on both sides (dual mono)."""
    _check_audio(x)
    if x.audio_mode == "pcr":
        return "[0:a:0][0:a:1]amerge=inputs=2"
    return "[0:a:0]pan=stereo|c0=c0|c1=c0"


def encode_command(src: Path, out: Path, x: XDCAMProfile, progress_file: Path | None = None) -> list[str]:
    """The ffmpeg command. Video filters and codec settings follow V3's render exactly."""
    graph, labels = audio_graph(x)
    vf = f"scale={x.width}:{x.height}:flags=bicubic,setsar=1,fps={x.fps},setfield={x.field_order}"
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-y"]
    if progress_file is not None:
        cmd += ["-progress", str(progress_file)]
    cmd += ["-i", str(src), "-filter_complex", graph, "-map", "0:v:0"]
    for lab in labels:
        cmd += ["-map", lab]
    cmd += ["-vf", vf,
            "-c:v", "mpeg2video", "-pix_fmt", x.pix_fmt,
            "-b:v", x.bitrate, "-minrate", x.bitrate, "-maxrate", x.bitrate, "-bufsize", x.bufsize,
            "-flags", "+ildct+ilme",  # field order is set by setfield in -vf; "-top" is rejected by newer ffmpeg
            "-g", str(x.gop), "-bf", str(x.bframes),
            "-c:a", x.audio_codec, "-ar", str(x.audio_rate),
            "-f", x.container, str(out)]
    return cmd


def to_xdcam(src, out, profile: XDCAMProfile | None = None, cfg: ProjectConfig | None = None,
             cancel: threading.Event | None = None) -> XDCAMResult:
    """Encode `src` (a finished programme) to the broadcast file `out`. Frame count must be unchanged."""
    x, cfg = profile or XDCAMProfile(), cfg or ProjectConfig()
    src, out = Path(src), Path(out)
    require_tools()
    _check_audio(x)
    if out.suffix.lower() != f".{x.container}":
        raise XDCAMError(f"output name must end in .{x.container}, got {out.name}")
    try:
        info = probe(src)
    except Exception as e:
        raise XDCAMError(f"cannot read {src}: {e}") from e
    if info.audio is None:
        raise XDCAMError("the programme has no audio; broadcast delivery needs audio")
    if info.video.r_frame_rate != cfg.fps:
        raise XDCAMError(f"programme is {info.video.r_frame_rate} fps, expected {cfg.fps}; render it first")
    frames = len(video_timestamps(src))

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix=".xdcam-", dir=out.parent))
    tmp = tmp_dir / ("work." + x.container)
    prog = tmp_dir / "progress.txt"
    prog.write_text("")
    try:
        timeout = max(x.min_timeout, info.duration * x.timeout_factor)
        cmd = encode_command(src, tmp, x, prog)
        r = run(cmd, timeout, cancel=cancel, stall_file=prog, stall_timeout=x.stall_seconds or None)
        if r.returncode != 0 or not tmp.is_file():
            raise XDCAMError("XDCAM encode failed: " + r.stderr.strip()[-300:])
        got = len(video_timestamps(tmp))
        if got != frames:
            raise XDCAMError(f"XDCAM encode has {got} frames but the programme has {frames}")
        with open(tmp, "r+b") as f:  # fsync needs a writable handle; a read-only one gives EBADF on Windows
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, out)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return XDCAMResult(out, frames, info.duration, cmd)


def _ffprobe_streams(path: Path) -> dict:
    r = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], 60)
    if r.returncode != 0:
        raise XDCAMError(r.stderr.strip()[-200:] or "ffprobe failed")
    return json.loads(r.stdout)


def check_spec(path, x: XDCAMProfile | None = None):
    """Return a list of verify.Check for the broadcast spec. Never raises for a bad file."""
    from .verify import Check
    x = x or XDCAMProfile()
    checks: list[Check] = []
    add = lambda n, s, d: checks.append(Check(n, s, d))
    try:
        data = _ffprobe_streams(Path(path))
    except (XDCAMError, ToolError, ValueError) as e:
        add("xdcam", FAIL, f"cannot read stream parameters: {e}")
        return checks
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = [s for s in streams if s.get("codec_type") == "audio"]
    fmt = data.get("format", {}).get("format_name", "")
    if v is None:
        add("xdcam", FAIL, "no video stream")
        return checks

    bad = []
    if x.container not in fmt.split(","):
        bad.append(f"container is {fmt or 'unknown'}, expected {x.container}")
    if v.get("codec_name") != "mpeg2video":
        bad.append(f"video codec is {v.get('codec_name')}, expected mpeg2video")
    if (v.get("width"), v.get("height")) != (x.width, x.height):
        bad.append(f"picture is {v.get('width')}x{v.get('height')}, expected {x.width}x{x.height}")
    if v.get("profile") not in (None, "4:2:2"):
        bad.append(f"MPEG-2 profile is {v.get('profile')}, expected 4:2:2")
    if v.get("pix_fmt") != x.pix_fmt:
        bad.append(f"pixel format is {v.get('pix_fmt')}, expected {x.pix_fmt} (4:2:2)")
    if v.get("field_order") != ("tt" if x.field_order == "tff" else "bb"):
        bad.append(f"field order is {v.get('field_order')}, expected {'tt' if x.field_order == 'tff' else 'bb'} "
                   f"({'top' if x.field_order == 'tff' else 'bottom'} field first)")
    add("xdcam video", FAIL if bad else PASS,
        "; ".join(bad) or f"mpeg2video 4:2:2 {x.width}x{x.height} interlaced, {x.field_order.upper()}, in {x.container.upper()}")

    want = _bits(x.bitrate)
    try:
        got = int(v.get("bit_rate"))
    except (TypeError, ValueError):
        got = 0
    if not got:
        add("xdcam rate", WARN, "the file does not state its video bit rate; check it on the playout side")
    elif abs(got - want) > want * x.bitrate_tolerance:
        add("xdcam rate", FAIL, f"video bit rate is {got / 1e6:.1f} Mbps, expected {want / 1e6:.0f} Mbps "
                                f"(+/-{x.bitrate_tolerance:.0%})")
    else:
        add("xdcam rate", PASS, f"video bit rate {got / 1e6:.1f} Mbps")

    bad = []
    if len(a) != x.audio_tracks:
        bad.append(f"{len(a)} audio stream(s), expected {x.audio_tracks} mono tracks")
    for i, st in enumerate(a, 1):
        if st.get("codec_name") != x.audio_codec:
            bad.append(f"track {i}: audio codec is {st.get('codec_name')}, expected {x.audio_codec}")
        if int(st.get("sample_rate") or 0) != x.audio_rate:
            bad.append(f"track {i}: audio is {st.get('sample_rate')} Hz, expected {x.audio_rate}")
        if int(st.get("channels") or 0) != 1:
            bad.append(f"track {i}: {st.get('channels')} channel(s), expected 1 (one mono channel per track)")
        if len(bad) >= 4:
            break
    layout = "L on track 1, R on track 2 (stereo, unmixed)" if x.audio_mode == "pcr" else "mono mix on track 1"
    add("xdcam audio", FAIL if bad else PASS,
        "; ".join(bad) or f"{x.audio_codec} {x.audio_rate} Hz, {x.audio_tracks} mono tracks ({layout} when made here)")
    return checks


def _bits(text: str) -> int:
    t = text.strip().lower()
    mult = {"k": 1_000, "m": 1_000_000}.get(t[-1], 1)
    return int(float(t[:-1] if t[-1] in "km" else t) * mult)
