"""FCPXML 1.10 export: the edit list (or a compiled multicam timeline) as a Final Cut Pro X project.

The EDL stays the single source of truth; this only writes it out for another editor. Nothing here renders anything.

What is written
- Picture: one `asset-clip` per EDL segment on the spine, pointing at the ORIGINAL file (the editor relinks to the
  real media, never to the conformed masters). Every time is an exact rational number of seconds built from the frame
  number (`N*1001/30000s` at 29.97), so no cut ever lands off the frame grid.
- Sound from elsewhere (a recorder, another camera, or the picture's own sound shifted): the picture clip's own sound is
  switched off and the sound is a connected clip on lane -1, positioned to the exact sample (`samples/48000s`). Segments
  that continue the same sound without a break (the usual multicam case: many camera cuts over one recorder) become ONE
  connected clip, so the editor sees one continuous sound clip instead of a cut at every camera change.
- Not written: transitions, effects, colour, multicam clips with angles (a multicam timeline is exported as its
  finished cuts), source timecode (every asset starts at 0).

Not tried in Final Cut Pro, DaVinci Resolve or Premiere here: check one export in each editor you deliver to.
"""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from .plan import EDL, PlanError
from .proc import run

FCPXML_VERSION = "1.10"
_AUDIO_RATES = (44100, 48000, 88200, 96000)


class FCPXMLError(PlanError):
    pass


@dataclass
class FCPXMLResult:
    path: Path
    segments: int
    audio_clips: int
    frames: int
    warnings: list[str]


# --- media facts --------------------------------------------------------------

def probe_media(path) -> dict:
    """What the exporter needs to know about an original file: picture size, length, sound length and rate."""
    p = Path(path)
    if not p.is_file():
        raise FCPXMLError(f"the original file is not there: {path}")
    res = run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(p)], 60)
    if res.returncode != 0:
        raise FCPXMLError(f"cannot read {path}: {res.stderr.strip()[:200]}")
    import json
    try:
        d = json.loads(res.stdout)
    except ValueError:
        raise FCPXMLError(f"cannot read {path}") from None
    streams = d.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt_dur = float(d.get("format", {}).get("duration") or 0)
    out = {"path": str(p.resolve()), "has_video": v is not None, "has_audio": a is not None}
    if v:
        out["width"], out["height"] = int(v["width"]), int(v["height"])
        out["video_seconds"] = float(v.get("duration") or fmt_dur)
    if a:
        out["audio_rate"] = int(a.get("sample_rate") or 48000)
        out["audio_channels"] = int(a.get("channels") or 2)
        out["audio_seconds"] = float(a.get("duration") or fmt_dur)
    return out


# --- exact times --------------------------------------------------------------

class _Times:
    def __init__(self, fps: Fraction):
        self.fd = 1 / fps                     # frame duration, exact

    def frames(self, n: int) -> str:
        """A whole number of frames as FCPXML time, unreduced: 25 fps -> 'N/25s', 29.97 -> 'N*1001/30000s'."""
        if n == 0:
            return "0s"
        return f"{n * self.fd.numerator}/{self.fd.denominator}s"

    @staticmethod
    def seconds(x: Fraction) -> str:
        x = Fraction(x)
        if x == 0:
            return "0s"
        return f"{x.numerator}s" if x.denominator == 1 else f"{x.numerator}/{x.denominator}s"


def _uri(path: str) -> str:
    return Path(path).resolve().as_uri()


def _safe(text: str) -> str:
    return re.sub(r"\s+", " ", str(text)).strip()


# --- the export ---------------------------------------------------------------

def export_fcpxml(edl: EDL, out_path, media: dict | None = None, event: str | None = None,
                  project: str | None = None, sample_rate: int = 48000,
                  field_order: str | None = None, number_pieces: bool = False, ref_layer: bool = False,
                  audio_role: str | None = None, mix: dict | None = None) -> FCPXMLResult:
    """Write `edl` as FCPXML 1.10 to `out_path` (atomically).

    `field_order`: None for a progressive timeline; "upper first" or "lower first" for an interlaced one (1080i25 opens in
    Final Cut Pro as "1080i HD, 25i" rather than 1080p25).
    V3's timeline conveniences: `number_pieces` names every piece 01_name, 02_name ... so the editor can shuffle shots and still see
    the original order; `ref_layer` connects the untouched original under EVERY piece (same moment, sound muted) so edited and original can be compared; `audio_role` (for example "dialogue") sets the audio role of the picture clips.
    V7.1 `mix` (from mix.resolve): a voice-over and music, each a connected audio clip on lanes -3 and -4 of the first clip, at its start, end and level in dB
    (the music's role is "music"). Fades, the dip under the voice and the lowering of the clips' own sound are NOT written; the editor does those.
    `media` may supply {source_id: probe_media()-style dict} so the originals need not be on this machine
    (keys: width, height, video_seconds, audio_seconds, audio_rate, audio_channels, has_video, has_audio, path).
    Otherwise each original is probed."""
    edl.validate()
    fr = edl.frame_rate
    tm = _Times(edl.fps)
    warnings: list[str] = []

    media = dict(media or {})
    for sid, src in edl.sources.items():
        if sid not in media:
            media[sid] = probe_media(src["path"])
        media[sid].setdefault("path", src["path"])

    # what each source is needed for
    picture_ids = sorted({s.source for s in edl.segments})
    sound_ids = sorted({s.sound for s in edl.segments if s.audio_source or s.audio_shift_samples})
    for sid in picture_ids:
        if not media[sid].get("has_video"):
            raise FCPXMLError(f"source {sid!r} has no picture, but the edit list uses it for picture")
    for sid in sound_ids:
        if not media[sid].get("has_audio"):
            raise FCPXMLError(f"source {sid!r} has no sound, but the edit list uses it for sound")

    # picture length needed per source, sound samples needed per source
    need_frames = {sid: max(s.out_frame for s in edl.segments if s.source == sid) for sid in picture_ids}
    need_samples: dict[str, int] = {}
    for s in edl.segments:
        if s.audio_source or s.audio_shift_samples:
            hi = fr.frames_to_samples(s.out_frame, sample_rate) + s.audio_shift_samples
            lo = fr.frames_to_samples(s.in_frame, sample_rate) + s.audio_shift_samples
            if lo < 0:
                raise FCPXMLError(f"the sound for a segment of {s.source!r} would start before the start of {s.sound!r}")
            need_samples[s.sound] = max(need_samples.get(s.sound, 0), hi)

    root = ET.Element("fcpxml", version=FCPXML_VERSION)
    res = ET.SubElement(root, "resources")

    first = media[picture_ids[0]]
    if field_order not in (None, "upper first", "lower first"):
        raise FCPXMLError('field_order must be None, "upper first" or "lower first"')
    fmt = ET.SubElement(res, "format", id="r1", frameDuration=tm.frames(1), width=str(first["width"]),
                        height=str(first["height"]), colorSpace="1-1-1 (Rec. 709)")
    if field_order:
        fmt.set("fieldOrder", field_order)
        if (fmt.get("width"), fmt.get("height"), fr.frames_to_seconds(1)) == ("1920", "1080", Fraction(1, 25)):
            fmt.set("name", "FFVideoFormat1080i50")           # Final Cut's name for 1080i25

    n = 1
    pic_asset: dict[str, str] = {}
    snd_asset: dict[str, str] = {}

    def audio_attrs(m: dict) -> dict:
        rate = int(m.get("audio_rate") or sample_rate)
        return {"audioSources": "1", "audioChannels": str(int(m.get("audio_channels") or 2)),
                "audioRate": str(rate if rate in _AUDIO_RATES else sample_rate)}

    for sid in picture_ids:
        m = media[sid]
        n += 1
        pic_asset[sid] = f"r{n}"
        probed = fr.seconds_to_frames(Fraction(str(m.get("video_seconds") or 0)), "round")
        frames = max(probed, need_frames[sid])
        if probed and need_frames[sid] > probed:
            warnings.append(f"{sid}: the edit list reaches frame {need_frames[sid]} but the original has about {probed} "
                            f"frames; check the original is the file that was conformed")
        a = ET.SubElement(res, "asset", id=pic_asset[sid], name=_safe(sid), start="0s", duration=tm.frames(frames),
                          hasVideo="1", format="r1", videoSources="1")
        if m.get("has_audio"):
            a.set("hasAudio", "1")
            for k, v in audio_attrs(m).items():
                a.set(k, v)
        ET.SubElement(a, "media-rep", kind="original-media", src=_uri(m["path"]))
    for sid in sound_ids:
        m = media[sid]
        n += 1
        snd_asset[sid] = f"r{n}"
        rate = int(m.get("audio_rate") or sample_rate)
        probed = int(round(float(m.get("audio_seconds") or 0) * rate))
        samples = max(probed, -(-need_samples[sid] * rate // sample_rate))
        if probed and need_samples[sid] * rate > probed * sample_rate:
            warnings.append(f"{sid}: the edit list needs more sound than the original has; check the original file")
        a = ET.SubElement(res, "asset", id=snd_asset[sid], name=_safe(sid) + " (sound)", start="0s",
                          duration=tm.seconds(Fraction(samples, rate)), hasAudio="1")
        for k, v in audio_attrs(m).items():
            a.set(k, v)
        ET.SubElement(a, "media-rep", kind="original-media", src=_uri(m["path"]))

    total = edl.total_frames
    lib = ET.SubElement(root, "library")
    ev = ET.SubElement(lib, "event", name=_safe(event or edl.title))
    pr = ET.SubElement(ev, "project", name=_safe(project or edl.title))
    seq = ET.SubElement(pr, "sequence", format="r1", duration=tm.frames(total), tcStart="0s",
                        tcFormat="DF" if fr.drop_capable else "NDF", audioLayout="stereo",
                        audioRate="48k" if sample_rate == 48000 else "44.1k" if sample_rate == 44100 else "96k")
    spine = ET.SubElement(seq, "spine")

    pos = 0
    audio_clips = 0
    run_el: ET.Element | None = None          # the connected sound clip that may still continue
    run_state: dict = {}
    multi = len(edl.segments) > 1
    first_clip = None
    for n_seg, seg in enumerate(edl.segments, 1):
        label = f"{n_seg:02d}_{seg.source}" if (number_pieces and multi) else seg.source
        clip = ET.SubElement(spine, "asset-clip", ref=pic_asset[seg.source], offset=tm.frames(pos),
                             name=_safe(label), start=tm.frames(seg.in_frame), duration=tm.frames(seg.length),
                             format="r1", tcFormat="DF" if fr.drop_capable else "NDF")
        if audio_role:
            clip.set("audioRole", audio_role)
        if first_clip is None:
            first_clip = clip
        external = bool(seg.audio_source or seg.audio_shift_samples)
        if external:
            m = media[seg.source]
            if m.get("has_audio"):
                ch = int(m.get("audio_channels") or 2)
                ET.SubElement(clip, "audio-channel-source", srcCh=", ".join(str(i + 1) for i in range(ch)),
                              role="dialogue", active="0")
            lo = fr.frames_to_samples(seg.in_frame, sample_rate) + seg.audio_shift_samples
            hi = fr.frames_to_samples(seg.out_frame, sample_rate) + seg.audio_shift_samples
            if run_el is not None and run_state["sound"] == seg.sound and run_state["next_sample"] == lo:
                run_state["frames"] += seg.length             # the sound carries straight on: one clip
                run_el.set("duration", tm.frames(run_state["frames"]))
            else:
                rate = int(media[seg.sound].get("audio_rate") or sample_rate)
                if rate != sample_rate:
                    warnings.append(f"{seg.sound}: sound is {rate} Hz, not {sample_rate}; positions are exact in time")
                run_el = ET.SubElement(clip, "asset-clip", ref=snd_asset[seg.sound], lane="-1",
                                       offset=tm.frames(seg.in_frame), name=_safe(seg.sound),
                                       start=tm.seconds(Fraction(lo, sample_rate)), duration=tm.frames(seg.length))
                run_state = {"sound": seg.sound, "next_sample": hi, "frames": seg.length}
                audio_clips += 1
            run_state["next_sample"] = hi
        else:
            run_el = None
        if ref_layer:
            # V6.2: the ORIGINAL under EVERY edited piece. Same source, same moment (start = the piece's own start in the
            # original), exactly the piece's length, on its own lane below the picture, sound muted. Because it is connected
            # to its piece it travels with it when the editor trims or moves the piece, so edited (top) and original (below)
            # can be compared by switching the top clip off. Neighbouring originals touch but never overlap, so one lane is enough.
            ref = ET.SubElement(clip, "asset-clip", ref=pic_asset[seg.source], lane="-2" if external else "-1",
                                offset=tm.frames(seg.in_frame), name=_safe(f"ORIG_{n_seg:02d}_{seg.source}"),
                                start=tm.frames(seg.in_frame), duration=tm.frames(seg.length), format="r1",
                                tcFormat="DF" if fr.drop_capable else "NDF")
            ET.SubElement(ref, "adjust-volume", amount="-96dB")
        pos += seg.length

    if mix and first_clip is not None:
        first_at = fr.frames_to_seconds(edl.segments[0].in_frame)           # a connected clip's offset counts from the start of its parent's source
        fx = lambda v: Fraction(float(v)).limit_denominator(48000)         # noqa: E731
        for role, lane, label, arole in (("vo", "-3", "VOICE-OVER", "dialogue"), ("bgm", "-4", "MUSIC", "music")):
            t = (mix or {}).get(role)
            if not t:
                continue
            m = probe_media(t["path"])
            n += 1
            rate = int(m.get("audio_rate") or sample_rate)
            a = ET.SubElement(res, "asset", id=f"r{n}", name=label, start="0s", duration=tm.seconds(fx(m.get("audio_seconds") or 0)), hasAudio="1")
            for k, v in audio_attrs(m).items():
                a.set(k, v)
            ET.SubElement(a, "media-rep", kind="original-media", src=_uri(m["path"]))
            ac = ET.SubElement(first_clip, "asset-clip", ref=f"r{n}", lane=lane, offset=tm.seconds(first_at + fx(t["start"])), name=label,
                               start=tm.seconds(fx(t["from"])), duration=tm.seconds(fx(t["end"] - t["start"])), audioRole=arole)
            ET.SubElement(ac, "adjust-volume", amount=f"{t['db']:g}dB")
            audio_clips += 1
        warnings.append("voice-over and music are connected audio clips (lanes -3 and -4) at their start, end and level; fades, the music's dip under the "
                        "voice and lowering the clips' own sound are not in the timeline file: do them in the editor")

    _indent(root)
    text = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + ET.tostring(root, encoding="unicode") + "\n"
    out = Path(out_path)
    tmp = out.with_suffix(out.suffix + f".tmp-{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, out)
    return FCPXMLResult(out, len(edl.segments), audio_clips, total, warnings)


def export_multicam(mc, out_path, **kw) -> FCPXMLResult:
    """The multicam project's finished cuts (overrides included) as FCPXML. Unconfirmed sources are refused, as for rendering."""
    return export_fcpxml(mc.compile(), out_path, **kw)


def _indent(el: ET.Element, level: int = 0) -> None:
    pad = "\n" + "    " * level
    if len(el):
        if not (el.text or "").strip():
            el.text = pad + "    "
        for child in el:
            _indent(child, level + 1)
            if not (child.tail or "").strip():
                child.tail = pad + "    "
        if not (el[-1].tail or "").strip():
            el[-1].tail = pad
