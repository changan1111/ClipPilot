"""V7.1: a voice-over and background music laid on the finished programme, each with its own start, end and level in dB.

The person supplies the two files; ClipPilot supplies no music and no voice. Every setting is plain:
    start   second of the PROGRAMME where the track begins            (5, 0:05, 1:30 ...)
    end     second of the programme where it stops; empty = the end of its file, or of the programme
    from    second INSIDE the file to begin playing from (skip a long quiet intro)
    db      level of the track in dB (0 = as recorded, -20 = much quieter; the music is usually -18 to -24)
    fade    seconds of fade in and fade out
    nat_db  how much the clips' own sound is lowered while the voice-over speaks (negative; 0 = untouched)
    duck_db how much EXTRA the music dips while the voice-over speaks (negative; 0 = steady)
The levels change smoothly (a 0.5 s ramp), never with a click. A start after the end, a time past the end of the programme, or a
level out of range is refused with a message. A file shorter than its window ends early and says so. Nothing is looped.

`render` mixes the picture's sound, the voice-over and the music with ffmpeg and keeps the picture untouched. The Final Cut timeline
gets the two tracks as connected audio clips at their start, end and level; fades and the dips are not written into the timeline file.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from . import proc

AUDIO_EXT = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".aif", ".aiff", ".ogg", ".opus", ".wma"}
RAMP = 0.5                          # seconds a level takes to change
DB_MIN, DB_MAX = -60.0, 12.0
DEFAULTS = {"vo": {"db": 0.0, "fade": 0.1}, "bgm": {"db": -20.0, "fade": 2.0}}
NAT_DB, DUCK_DB = -12.0, 0.0


class MixError(ValueError):
    pass


def parse_time(v, what: str = "time") -> float | None:
    """5, '5', '0:05', '1:30', '1:02:03', '5.5' -> seconds. Empty -> None."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, bool):
        raise MixError(f"{what}: not a time")
    if isinstance(v, (int, float)):
        x = float(v)
    else:
        t = str(v).strip().lower().rstrip("s").strip()
        if not re.fullmatch(r"\d+(\.\d+)?(:[0-5]?\d(\.\d+)?){0,2}", t):
            raise MixError(f"{what}: '{v}' is not a time (use 5, 0:05 or 1:30)")
        x = 0.0
        for part in t.split(":"):
            x = x * 60 + float(part)
    if not 0 <= x < 24 * 3600:
        raise MixError(f"{what}: {v} is out of range")
    return x


def _number(v, what: str, lo: float, hi: float, default: float) -> float:
    if v is None or (isinstance(v, str) and not v.strip()):
        return default
    if isinstance(v, bool):
        raise MixError(f"{what}: not a number")
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise MixError(f"{what}: '{v}' is not a number") from None
    if not lo <= x <= hi:
        raise MixError(f"{what}: {x:g} is outside {lo:g} to {hi:g}")
    return x


def parse_track(d, role: str, check_path) -> dict | None:
    """Validate one track. `check_path(raw) -> absolute path string` raises MixError for a file that may not be used."""
    if not d or not isinstance(d, dict) or not str(d.get("path") or "").strip():
        return None
    label = "voice-over" if role == "vo" else "music"
    dflt = DEFAULTS[role]
    start = parse_time(d.get("start"), f"{label} start") or 0.0
    end = parse_time(d.get("end"), f"{label} end")
    if end is not None and end <= start:
        raise MixError(f"{label}: the end ({end:g} s) must be after the start ({start:g} s)")
    return {"path": check_path(d["path"]), "start": start, "end": end,
            "from": parse_time(d.get("from"), f"{label} start-from") or 0.0,
            "db": _number(d.get("db"), f"{label} level (dB)", DB_MIN, DB_MAX, dflt["db"]),
            "fade": _number(d.get("fade"), f"{label} fade (s)", 0.0, 30.0, dflt["fade"])}


def parse_mix(d, check_path) -> dict | None:
    """-> {"vo": track|None, "bgm": track|None, "nat_db": x, "duck_db": y} or None when no track was given."""
    if not d or not isinstance(d, dict):
        return None
    out = {"vo": parse_track(d.get("vo"), "vo", check_path), "bgm": parse_track(d.get("bgm"), "bgm", check_path),
           "nat_db": _number(d.get("nat_db"), "clips' own sound under the voice (dB)", DB_MIN, 0.0, NAT_DB),
           "duck_db": _number(d.get("duck_db"), "music dip under the voice (dB)", DB_MIN, 0.0, DUCK_DB)}
    return out if (out["vo"] or out["bgm"]) else None


def resolve(mix: dict, total_s: float, audio_seconds) -> tuple[dict, list[str]]:
    """Fit the tracks to a programme of `total_s` seconds. `audio_seconds(path)` -> the length of that file (or None).
    -> ({"vo": {... "end": real end ...}, "bgm": ..., "nat_db", "duck_db"}, warnings). Raises MixError for a window that cannot be placed."""
    out, warns = {"nat_db": mix["nat_db"], "duck_db": mix["duck_db"], "vo": None, "bgm": None}, []
    for role, label in (("vo", "voice-over"), ("bgm", "music")):
        t = mix.get(role)
        if not t:
            continue
        t = dict(t)
        if t["start"] >= total_s - 0.05:
            raise MixError(f"{label} starts at {t['start']:g} s but the video is only {total_s:.1f} s long")
        if t["end"] is not None and t["end"] > total_s + 0.05:
            raise MixError(f"{label} ends at {t['end']:g} s but the video is only {total_s:.1f} s long")
        want = (t["end"] if t["end"] is not None else total_s) - t["start"]
        have = audio_seconds(t["path"])
        if have is None or have <= 0:
            raise MixError(f"{label}: the file has no sound that can be read ({Path(t['path']).name})")
        if t["from"] >= have:
            raise MixError(f"{label}: start-from {t['from']:g} s is past the end of the file ({have:.1f} s)")
        avail = have - t["from"]
        if avail < want - 0.05:
            warns.append(f"{label} file is shorter than its window: it ends at {t['start'] + avail:.1f} s (nothing is looped)")
            want = avail
        t["end"] = min(t["start"] + want, total_s)
        t["fade"] = min(t["fade"], (t["end"] - t["start"]) / 2)
        out[role] = t
    return out, warns


def _ramp(vs: float, ve: float) -> str:
    """ffmpeg expression: 0 before the voice, 1 while it speaks, smooth 0.5 s ramps either side."""
    return f"(clip((t-{vs - RAMP:.3f})/{RAMP},0,1)-clip((t-{ve:.3f})/{RAMP},0,1))"


def build_filter(r: dict, has_audio: bool, total_s: float, channels: int, rate: int, normalize_opt: bool = True) -> tuple[str, list]:
    """-> (filter_complex text, extra input paths in order). Input 0 is the programme; the extra inputs follow as 1, 2."""
    lay = "stereo"
    parts, labels, inputs = [], [], []
    vo, bg = r["vo"], r["bgm"]
    ramp = _ramp(vo["start"], vo["end"]) if vo else None
    if has_audio:
        base = f"[0:a]aformat=sample_rates={rate}:channel_layouts={lay}"
    else:
        base = f"anullsrc=channel_layout={lay}:sample_rate={rate},atrim=duration={total_s:.3f}"
    if vo and r["nat_db"]:
        base += f",volume='pow(10,{r['nat_db']:.3f}*{ramp}/20)':eval=frame"
    parts.append(base + "[nat]")
    labels.append("[nat]")
    for role, t in (("vo", vo), ("bgm", bg)):
        if not t:
            continue
        inputs.append(t["path"])
        idx = len(inputs)
        dur = t["end"] - t["start"]
        ch = (f"[{idx}:a]atrim=start={t['from']:.3f}:duration={dur:.3f},asetpts=PTS-STARTPTS,"
              f"aformat=sample_rates={rate}:channel_layouts={lay}")
        if t["fade"] > 0:
            ch += f",afade=t=in:st=0:d={t['fade']:.3f},afade=t=out:st={dur - t['fade']:.3f}:d={t['fade']:.3f}"
        ms = int(round(t["start"] * 1000))
        if ms:
            ch += f",adelay={ms}|{ms}"
        if role == "bgm" and vo and r["duck_db"]:
            ch += f",volume='pow(10,({t['db']:.3f}+{r['duck_db']:.3f}*{ramp})/20)':eval=frame"
        else:
            ch += f",volume={t['db']:.3f}dB"
        parts.append(ch + f"[{role}]")
        labels.append(f"[{role}]")
    n = len(labels)
    mixer = f"{''.join(labels)}amix=inputs={n}:duration=first"
    if normalize_opt:
        mixer += ":normalize=0"
    tail = f",volume={n}" if not normalize_opt else ""
    parts.append(mixer + tail + f",alimiter=limit=0.97,aformat=channel_layouts={'mono' if channels == 1 else 'stereo'}[mix]")
    return ";".join(parts), inputs


def apply_mix(src, out, r: dict, total_s: float, has_audio: bool, channels: int, rate: int = 48000, bitrate: str = "192k",
              cancel=None, timeout: float = 900.0, loudness=None) -> str:
    """Write `out`: the picture of `src` untouched (stream copy) and the mixed sound. Raises MixError when ffmpeg refuses.

    `loudness` (a RenderProfile, or anything with loudness_target / loudness_peak / loudness_lra) puts the FINISHED mix at the channel's loudness
    target: the render already did that for the programme alone, but a voice-over and music change it, so it is done again on the mix
    (measure, then one fixed gain, as the render does). -> a short note for the QC report ("" when no target is set)."""
    from .render import _loudnorm, _parse_loudnorm               # the same measure-then-gain the render uses
    last = ""
    for normalize_opt in (True, False):                          # amix's `normalize` needs a recent ffmpeg; older ones scale by 1/N instead
        graph, extra = build_filter(r, has_audio, total_s, channels, rate, normalize_opt)

        def cmd(g, tail, level="error"):
            c = ["ffmpeg", "-y", "-v", level, "-nostdin", "-i", str(src)]
            for p in extra:
                c += ["-i", str(p)]
            return c + ["-filter_complex", g] + tail
        note, amap, g_final = "", "[mix]", graph
        if loudness is not None and getattr(loudness, "loudness_target", None) is not None:
            res = proc.run(cmd(graph + f";[mix]{_loudnorm(loudness)}[lm]", ["-map", "[lm]", "-f", "null", "-"], "info"), timeout=timeout, cancel=cancel)
            m = _parse_loudnorm(res.stderr) if res.returncode == 0 else None
            if m is None:
                note = "not re-applied after the mix (the loudness of the mix could not be measured)"
                if res.returncode != 0 and "normalize" in (res.stderr or ""):
                    last = (res.stderr or "")[-400:]
                    continue
            else:
                g_final = graph + f";[mix]{_loudnorm(loudness, m)},aresample={rate}[mixl]"
                amap = "[mixl]"
                note = f"{float(m['input_i']):.1f} LUFS -> {loudness.loudness_target:g} LUFS (measured again on the mix)"
        res = proc.run(cmd(g_final, ["-map", "0:v:0", "-map", amap, "-c:v", "copy", "-c:a", "aac", "-b:a", bitrate, "-ar", str(rate),
                                     "-movflags", "+faststart", str(out)]), timeout=timeout, cancel=cancel)
        if res.returncode == 0:
            return note
        last = (res.stderr or "")[-400:]
        if "normalize" not in last:
            break
    raise MixError("the sound mix failed: " + last.strip())
