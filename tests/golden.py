"""Generate small synthetic test clips with known properties.

Every sync clip is black until t=1.2 s, then white, with silence until 1.2 s,
then a 1 kHz tone. So the picture flash and the tone should line up at 1.2 s.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

ONSET = 1.2
DURATION = 4


def _video_src(rate: str, vfr: bool) -> str:
    src = (f"color=c=black:s=320x180:r={rate}:d={DURATION},"
           f"drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='gte(t,{ONSET})'")
    if vfr:  # drop every 7th frame, keep original timestamps: uneven spacing, like a phone
        src += ",select='mod(n,7)'"
    return src


def _audio_src() -> str:
    return (f"aevalsrc=exprs='if(gte(t,{ONSET}),0.8*sin(2*PI*1000*t),0)'"
            f":sample_rate=44100:duration={DURATION}")


def _ffmpeg(args: list[str]) -> None:
    r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", *args],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr)


def make_clip(path: Path, rate: str, vfr: bool = False, audio: bool = True) -> None:
    args = ["-f", "lavfi", "-i", _video_src(rate, vfr)]
    if audio:
        args += ["-f", "lavfi", "-i", _audio_src(), "-c:a", "aac", "-b:a", "128k"]
    args += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if not vfr:
        _ffmpeg(args + [str(path)])
        return
    try:                       # keep the uneven timestamps instead of filling gaps
        _ffmpeg(args + ["-fps_mode", "vfr", str(path)])
    except RuntimeError:       # older ffmpeg
        _ffmpeg(args + ["-vsync", "vfr", str(path)])


def make_golden(out: Path) -> dict[str, Path]:
    out.mkdir(parents=True, exist_ok=True)
    clips = {
        "cfr25": dict(rate="25"),
        "vfr_phone": dict(rate="30", vfr=True),
        "ntsc2997": dict(rate="30000/1001"),
        "video_only": dict(rate="25", audio=False),
    }
    paths = {}
    for name, kw in clips.items():
        p = out / f"{name}.mp4"
        make_clip(p, **kw)
        paths[name] = p
    data = paths["cfr25"].read_bytes()
    trunc = out / "truncated.mp4"
    trunc.write_bytes(data[: len(data) // 5])
    garbage = out / "garbage.mp4"
    garbage.write_bytes(bytes(range(256)) * 400)
    paths["truncated"], paths["garbage"] = trunc, garbage
    return paths


def make_multicut(path: Path) -> None:
    """Red 1.00 s, blue 1.48 s, green 1.52 s at 25 fps: cuts at frames 25 and 62."""
    fc = ("color=c=red:s=320x180:r=25:d=1.00[a];color=c=blue:s=320x180:r=25:d=1.48[b];"
          "color=c=green:s=320x180:r=25:d=1.52[c];[a][b][c]concat=n=3:v=1:a=0[v]")
    _ffmpeg(["-filter_complex", fc, "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)])


def make_numbered(path: Path) -> None:
    """120 frames at 25 fps. Frame n has brightness 16+1.8n, inside the legal video range, so every frame is identifiable;
    a 1 kHz tone of 100 ms starts at each whole second."""
    v = "color=c=black:s=64x64:r=25:d=4.8,format=yuv420p,geq=lum='16+N*1.8':cb=128:cr=128"
    a = "aevalsrc=exprs='if(lt(mod(t,1),0.1),0.8*sin(2*PI*1000*t),0)':sample_rate=44100:duration=4.8"
    _ffmpeg(["-f", "lavfi", "-i", v, "-f", "lavfi", "-i", a, "-c:v", "libx264", "-crf", "10",
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(path)])


def make_programme(path: Path, amp: float = 0.0766, seconds: int = 6, gap: tuple | None = None,
                   black: tuple | None = None, pcm: bool = False, clip: bool = False) -> None:
    """A house-format programme: 25 fps, 48 kHz stereo. amp 0.0766 is about -23 LUFS for a 1 kHz tone.

    gap=(a, b): silence between a and b seconds. black=(a, b): black picture between a and b seconds.
    pcm: uncompressed audio in a .mov (exact sample values, used for the clipping test)."""
    v = f"testsrc2=s=320x180:r=25:d={seconds}"
    if black:
        v += f",drawbox=x=0:y=0:w=iw:h=ih:color=black:t=fill:enable='between(t,{black[0]},{black[1]})'"
    tone = f"clip(4*sin(2*PI*1000*t),-1,1)" if clip else f"{amp}*sin(2*PI*1000*t)"
    if gap:
        tone = f"if(between(t,{gap[0]},{gap[1]}),0,{tone})"
    a = f"aevalsrc=exprs='{tone}|{tone}':sample_rate=48000:duration={seconds}"
    codec = ["-c:a", "pcm_s16le"] if pcm else ["-c:a", "aac", "-b:a", "192k"]
    _ffmpeg(["-f", "lavfi", "-i", v, "-f", "lavfi", "-i", a, "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-g", "25", *codec, "-ar", "48000", str(path)])


def make_long_ids(path: Path, frames: int = 300, rate: str = "25") -> None:
    """Every frame identifiable: luma = 16+2*(N%100), blue chroma = 64+48*(N//100). Plus a pulse each second."""
    secs = frames / float(__import__("fractions").Fraction(rate))
    v = f"color=c=black:s=64x64:r={rate}:d={secs + 0.2},format=yuv420p,geq=lum='16+2*mod(N,100)':cb='64+48*floor(N/100)':cr=128"
    a = f"aevalsrc=exprs='if(lt(mod(t,1),0.1),0.8*sin(2*PI*1000*t),0)':sample_rate=44100:duration={secs + 0.2}"
    _ffmpeg(["-f", "lavfi", "-i", v, "-f", "lavfi", "-i", a, "-c:v", "libx264", "-crf", "10",
             "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)])


# --- stage 8: a picture clip with scratch sound, and a separate recording of the same sound ----------

def _noise(seconds: float, seed: int = 7) -> str:
    return f"anoisesrc=d={seconds}:c=white:r=44100:a=0.5:seed={seed}"


def make_scratch_picture(path: Path, seconds: float = 8, seed: int = 7) -> None:
    """Picture with noisy scratch sound (noise is easy to line up exactly, and it is lossy-coded like a camera's)."""
    _ffmpeg(["-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=25:duration={seconds}",
             "-f", "lavfi", "-i", _noise(seconds, seed), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
             "-shortest", str(path)])


def make_sound_recording(path: Path, lag: float = 0.72, seconds: float = 8, seed: int = 7, gain: float = 0.5,
                         extra_tail: float = 0.0) -> None:
    """The same sound recorded separately: its content happens `lag` seconds LATER than in the picture clip
    (negative lag: earlier). Quieter by `gain`, so the render's source of sound can be told apart."""
    if lag >= 0:
        af = f"adelay={int(round(lag * 1000))}|{int(round(lag * 1000))},volume={gain}"
        src = _noise(seconds, seed)
    else:
        af = f"atrim=start={-lag},asetpts=PTS-STARTPTS,volume={gain}"
        src = _noise(seconds, seed)
    if extra_tail:
        af += f",apad=pad_dur={extra_tail}"
    _ffmpeg(["-f", "lavfi", "-i", src, "-af", af, "-ac", "2", "-ar", "48000", str(path)])


# --- stage 9: several cameras and a recorder that saw the same event at different times --------------------------

def make_cam(path: Path, index: int, lag: float, pic_off: int, seconds: float, seed: int = 7) -> None:
    """A camera whose clock is `lag` seconds LATER than the timeline (clip time = timeline time + lag).

    Picture: luma = 16+2*mod(T,100) and blue chroma = 64+40*index, where T is the TIMELINE frame this picture belongs to
    (clip frame N shows T = N - pic_off), so any output frame says which camera it came from and which moment it is.
    Sound: the shared noise, moved by `lag` (silence in front when lag > 0, the start cut off when lag < 0)."""
    v = (f"color=c=black:s=64x64:r=25:d={seconds},format=yuv420p,"
         f"geq=lum='16+2*mod(N-({pic_off})+200,100)':cb={64 + 40 * index}:cr=128")
    af = f"adelay={int(round(lag * 1000))}|{int(round(lag * 1000))}" if lag >= 0 else f"atrim=start={-lag},asetpts=PTS-STARTPTS"
    _ffmpeg(["-f", "lavfi", "-i", v, "-f", "lavfi", "-i", _noise(20, seed), "-af", af, "-t", str(seconds),
             "-c:v", "libx264", "-crf", "10", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "1", str(path)])


def make_recorder(path: Path, lag: float, seconds: float, seed: int = 7) -> None:
    """A sound-only recorder, same convention as make_cam."""
    af = f"adelay={int(round(lag * 1000))}|{int(round(lag * 1000))}" if lag >= 0 else f"atrim=start={-lag},asetpts=PTS-STARTPTS"
    _ffmpeg(["-f", "lavfi", "-i", _noise(20, seed), "-af", af, "-t", str(seconds), "-ac", "2", "-ar", "48000", str(path)])


# camera A is the reference; B started 1.2 s after A, C 0.83 s before A (not a whole number of frames), the recorder 0.72 s before
MULTICAM_SET = {"A": dict(index=0, lag=0.0, pic_off=0, seconds=10),
                "B": dict(index=1, lag=-1.2, pic_off=-30, seconds=8),
                "C": dict(index=2, lag=0.83, pic_off=21, seconds=10)}
RECORDER = dict(lag=0.72, seconds=12)


def make_mic_cam(path: Path, tone_spans: list, seconds: float) -> None:
    """A camera whose own microphone hears a 440 Hz tone during `tone_spans` (CLIP time, seconds) and nothing otherwise."""
    expr = "+".join(f"between(t,{a},{b})" for a, b in tone_spans) or "0"
    _ffmpeg(["-f", "lavfi", "-i", f"testsrc2=size=64x64:rate=25:duration={seconds}",
             "-f", "lavfi", "-i", f"aevalsrc=exprs='if({expr},0.5*sin(2*PI*440*t),0)':sample_rate=44100:duration={seconds}",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "1", "-shortest", str(path)])
