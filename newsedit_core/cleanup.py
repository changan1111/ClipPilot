"""Interview clean-up (V6.3): shorten long pauses and remove filler words from a multicam interview, in the open.

What it does
    PAUSES    A stretch where no close microphone is at speaking level and that lasts longer than the level's trigger is shortened to the
              level's "kept" length (gentle 2.0 -> 0.8 s, standard 1.2 -> 0.5 s, tight 0.8 -> 0.35 s). The pause is found from the microphones'
              own loudness (the same measurement the camera switching uses), so it needs no speech model and works in any language.
    FILLERS   Words such as "um" and "uh" are removed when the speech-timing model (words.py) hears them. Only a filler that has a clean gap
              beside it is removed (at least 0.12 s of silence between it and the next or the previous word), and the cut is made 0.06 s
              clear of the neighbouring words. A filler with no gap on either side is left in and counted. The list of fillers is English by
              default and is set per newsroom with NEWSEDIT_FILLERS (comma separated; for example the Tamil or Hindi ones your editors use).
              Whisper often writes "um" out of a transcript: the model is given a prompt that keeps them, but it is not perfect, and a small
              model in a language other than English will hear fewer. Nothing is removed that was not heard.

What it never does
    It never reorders, repeats or rewrites anything: it only takes out frames, and only frames inside a pause or a filler that is
    flanked by silence. Every removal is listed (kind, where, how long, the word) so the editor sees it before anything is cut, and any one
    can be switched off (its id goes into `skip`). The result is always a cut of the same interview in the same order.

Jump cuts
    Taking a pause out of the middle of one shot makes a jump on the same camera. Where there is a wide camera that covers it, the shot AFTER
    the removal is switched to the wide, which hides the jump. If it cannot be hidden (it is the wide already, or the rest of the shot is
    too short) the cut stays and is listed as a jump cut for a person to look at.

The length: when the editor asked for N seconds, the clean-up works on a longer stretch of the interview and the programme is trimmed back to
N seconds afterwards, so cleaning does not make the story shorter than asked.
"""
from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path

from .multicam import Decision, MultiCam

# trigger (seconds a pause must last to be shortened), kept (seconds left)
LEVELS = {"off": None, "gentle": (2.0, 0.8), "standard": (1.2, 0.5), "tight": (0.8, 0.35)}
DEFAULT_FILLERS = ("um", "umm", "uh", "uhh", "uhm", "er", "err", "erm", "ah", "hmm", "mm", "mmm")
FILLER_PROMPT = "Umm, let me think like, hmm... Okay, here's what I'm, like, thinking. Uh, so, yeah."   # keeps fillers in the transcript
CLEAN_GAP_S = 0.12            # a filler needs at least this much silence beside it
EDGE_MARGIN_S = 0.06          # cuts are made this far from the neighbouring words
MIN_REMOVE_FRAMES = 3         # shorter than this is not worth a cut
MIN_WORD_PROBABILITY = 0.4
FILLER_LEN_S = (0.08, 1.2)    # a "filler" outside this length is not trusted
ID_RE = re.compile(r"^(pause|filler)-\d+$")


class CleanupError(ValueError):
    pass


def check_level(level: str) -> str:
    level = str(level or "off").strip().lower()
    if level not in LEVELS:
        raise CleanupError(f"tighten must be one of {', '.join(LEVELS)}, not {level!r}")
    return level


def filler_set() -> frozenset[str]:
    raw = os.environ.get("NEWSEDIT_FILLERS", "").strip()
    items = [x.strip().casefold() for x in raw.split(",") if x.strip()] if raw else list(DEFAULT_FILLERS)
    return frozenset(items)


def _norm(word: str) -> str:
    return re.sub(r"[^\w]+", "", word.casefold(), flags=re.UNICODE)


@dataclass(frozen=True)
class Removal:
    id: str
    kind: str                # "pause" or "filler"
    start: int               # timeline frames, [start, end)
    end: int
    text: str = ""
    why: str = ""

    @property
    def length(self) -> int:
        return self.end - self.start


# --- finding what to remove ------------------------------------------------------------------------------

def pause_removals(pauses, fps: float, level: str) -> list[Removal]:
    """`pauses` = [(start_frame, end_frame)] where nobody speaks. -> the part of each long pause that is taken out."""
    cfg = LEVELS[check_level(level)]
    if cfg is None:
        return []
    trigger, kept = cfg
    keep_f = int(round(kept * fps))
    out = []
    for a, b in pauses:
        if (b - a) / fps < trigger - 1e-9:
            continue
        head = keep_f - keep_f // 2
        tail = keep_f // 2
        s, e = a + head, b - tail
        if e - s >= MIN_REMOVE_FRAMES:
            out.append(Removal(f"pause-{s}", "pause", s, e, "", f"a pause of {(b - a) / fps:.1f} s shortened to {kept:g} s"))
    return out


def filler_removals(words, fillers, fps: float, lo_s: float = 0.0) -> tuple[list[Removal], dict]:
    """`words` = [(start_s, end_s, text, probability)] with times from the start of the stretch (`lo_s` = where that is on the timeline).
    -> (removals, stats). A filler is taken out only if it has a clean gap beside it."""
    ws = sorted(words, key=lambda w: (w[0], w[1]))
    out, stats = [], {"heard": 0, "removed": 0, "no_clean_gap": 0, "doubtful": 0}
    for i, (s, e, text, prob) in enumerate(ws):
        if _norm(text) not in fillers:
            continue
        stats["heard"] += 1
        if (prob is not None and prob < MIN_WORD_PROBABILITY) or not (FILLER_LEN_S[0] <= e - s <= FILLER_LEN_S[1]):
            stats["doubtful"] += 1
            continue
        prev_end = ws[i - 1][1] if i else None
        next_start = ws[i + 1][0] if i + 1 < len(ws) else None
        gap_before = (s - prev_end) if prev_end is not None else None          # None = the start of the stretch
        gap_after = (next_start - e) if next_start is not None else None
        lo = hi = None
        if gap_before is None or gap_before >= CLEAN_GAP_S:
            lo = s if gap_before is None else prev_end + EDGE_MARGIN_S
        if gap_after is None or gap_after >= CLEAN_GAP_S:
            hi = e if gap_after is None else next_start - EDGE_MARGIN_S
        if lo is None and hi is None:
            stats["no_clean_gap"] += 1
            continue
        a_s, b_s = (lo if lo is not None else s), (hi if hi is not None else e)
        start, end = math.ceil((lo_s + a_s) * fps), math.floor((lo_s + b_s) * fps)
        if end - start < MIN_REMOVE_FRAMES:
            stats["doubtful"] += 1
            continue
        out.append(Removal(f"filler-{start}", "filler", start, end, text.strip(), f"filler word \u201c{text.strip()}\u201d"))
        stats["removed"] += 1
    return out, stats


def merge_ranges(removals) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for r in sorted(removals, key=lambda r: (r.start, r.end)):
        if out and r.start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], r.end)
        else:
            out.append([r.start, r.end])
    return [(a, b) for a, b in out]


# --- taking the frames out of the decisions -----------------------------------------------------------------

def subtract(decisions, ranges) -> list[tuple[Decision, bool]]:
    """Cut `ranges` (timeline frames) out of the decisions. -> [(piece, join_before)]: `join_before` is True when frames were taken out
    between the previous piece and this one (the decisions run without gaps before the clean-up, so any gap is a removal)."""
    pieces: list[Decision] = []
    ranges = sorted(ranges)
    for d in sorted(decisions, key=lambda d: d.in_frame):
        pos = d.in_frame
        for a, b in ranges:
            if b <= pos or a >= d.out_frame:
                continue
            if a > pos:
                pieces.append(replace(d, in_frame=pos, out_frame=a))
            pos = max(pos, b)
        if pos < d.out_frame:
            pieces.append(replace(d, in_frame=pos, out_frame=d.out_frame))
    out: list[tuple[Decision, bool]] = []
    prev_end = None
    for d in pieces:
        out.append((d, prev_end is not None and d.in_frame > prev_end))
        prev_end = d.out_frame
    return out


def cover_jump_cuts(pieces, mc: MultiCam, wide: str | None, min_frames: int):
    """Where the same camera continues over a join, switch the piece after it to the wide camera if that hides the jump.
    -> (decisions, jump_cuts) with jump_cuts = [{"frame", "camera", "hidden": bool, "by": camera or None}]."""
    out: list[Decision] = []
    jumps = []
    for d, joined in pieces:
        if joined and out and out[-1].camera == d.camera:
            if wide and d.camera == wide:
                # the wide shot, with nobody speaking (a pause) or a settled wide: the join is not visible enough to need a person's eye
                jumps.append({"frame": d.in_frame, "camera": d.camera, "hidden": True, "by": None, "quiet_wide": True})
                out.append(d)
                continue
            by = None
            if wide and d.length >= min_frames and mc.ok(wide, d.in_frame, d.out_frame):
                by = wide
                d = replace(d, camera=wide)
            jumps.append({"frame": d.in_frame, "camera": out[-1].camera, "hidden": by is not None, "by": by, "quiet_wide": False})
        out.append(d)
    return out, jumps


def trim_programme(decisions, frames: int) -> list[Decision]:
    """Keep the first `frames` frames of the programme (the decisions are in order; gaps between them are not counted)."""
    out, left = [], frames
    for d in decisions:
        if left <= 0:
            break
        if d.length <= left:
            out.append(d)
            left -= d.length
        else:
            out.append(replace(d, out_frame=d.in_frame + left))
            left = 0
    return out


# --- speech ---------------------------------------------------------------------------------------------------

def _words_cache_path(mc: MultiCam, cache_root, lo: int, hi: int) -> Path | None:
    try:
        from . import words as W
        s = mc.sources[mc.audio]
        lang = os.environ.get("NEWSEDIT_WORD_LANG", "auto") or "auto"
        return Path(cache_root) / s.key / f"fillerwords_{W.model_name()}_{lang}_{lo}_{hi}.json"
    except Exception:                                                  # noqa: BLE001 - no cache is not an error
        return None


def hear_words(mc: MultiCam, cache_root, lo: int, hi: int, transcribe=None) -> list[tuple[float, float, str, float]]:
    """The words of the programme's sound source for timeline frames [lo, hi), seconds from `lo`. Cached next to the clip so the preview
    and the final job do not run the model twice."""
    from . import words as W
    path = _words_cache_path(mc, cache_root, lo, hi) if transcribe is None else None
    if path is not None:
        try:
            return [tuple(w) for w in json.loads(path.read_text())]
        except (OSError, ValueError):
            pass
    audio = W.extract_window(mc, mc.audio, cache_root, lo, hi)
    if transcribe is None:
        found = W.transcribe_audio(audio, prompt=FILLER_PROMPT)
    else:
        found = transcribe(audio)
    words = [(float(w.start), float(w.end), str(w.text), float(w.probability)) for w in found]
    if path is not None:
        try:
            path.write_text(json.dumps(words))
        except OSError:
            pass
    return words


# --- the whole step ---------------------------------------------------------------------------------------------

def apply(mc: MultiCam, cache_root, lo: int, hi: int, *, wide: str | None, silence_db: float, min_shot_seconds: float, level: str = "standard",
          fillers: bool = False, transcribe=None, skip=(), want_frames: int | None = None, progress=None) -> dict:
    """Clean `mc.decisions` (set by the shot rules) in place. -> info: {"items", "removed_s", "notes", "jump_cuts", "pauses", "fillers", ...}.
    Never raises for a measurement that fails: that part is skipped and said in a note."""
    from .editintel import analyse
    from .multicam_rules import envelopes_from_cache
    level = check_level(level)
    fps = float(mc.fps)
    skip = {str(x) for x in (skip or ()) if ID_RE.match(str(x))}
    notes: list[str] = []
    removals: list[Removal] = []
    stats = {"pauses": 0, "fillers": {}}

    if LEVELS[level] is not None:
        try:
            levels = envelopes_from_cache(mc, cache_root, lo, hi)
            an = analyse(levels, lo, hi, fps, wide=wide, silence_db=silence_db, min_pause_seconds=LEVELS[level][0])
            if an.quiet is None:
                notes.append("pauses were not shortened: no close microphone could tell speech from silence")
            else:
                removals += pause_removals(an.pauses, fps, level)
        except Exception as e:                                         # noqa: BLE001
            notes.append(f"pauses were not shortened ({type(e).__name__}: {e})")

    if fillers:
        from . import words as W
        if transcribe is None and not W.available():
            notes.append(f"filler words were not removed: {W.why_unavailable()}")
        else:
            try:
                if progress:
                    progress("speech", 0, 1)
                heard = hear_words(mc, cache_root, lo, hi, transcribe)
                fr, st = filler_removals(heard, filler_set(), fps, lo / fps)
                removals += fr
                stats["fillers"] = st
                if st["heard"] == 0:
                    notes.append("no filler words were heard (the model often leaves \u201cum\u201d and \u201cuh\u201d out; other languages need their own "
                                 "words in NEWSEDIT_FILLERS)")
                elif st["no_clean_gap"] or st["doubtful"]:
                    notes.append(f"{st['no_clean_gap'] + st['doubtful']} filler word(s) were left in: no clean gap beside them or not sure enough")
            except Exception as e:                                     # noqa: BLE001 - the model failing must not stop the plan
                notes.append(f"filler words were not removed ({type(e).__name__}: {e})")
            finally:
                if transcribe is None:
                    W.release()

    removals.sort(key=lambda r: (r.start, r.end))
    active = [r for r in removals if r.id not in skip]
    items = [{"id": r.id, "kind": r.kind, "from_s": round(r.start / fps, 2), "seconds": round(r.length / fps, 2), "text": r.text,
              "why": r.why, "skipped": r.id in skip} for r in removals]

    decisions = list(mc.decisions)
    jumps: list[dict] = []
    if active:
        min_f = max(1, int(round(min_shot_seconds * fps)))
        pieces = subtract(decisions, merge_ranges(active))
        decisions, jumps = cover_jump_cuts(pieces, mc, wide, min_f)
    if want_frames is not None:
        decisions = trim_programme(decisions, want_frames)
    mc.decisions = decisions

    removed_f = sum(b - a for a, b in merge_ranges(active))
    n_p = sum(1 for r in active if r.kind == "pause")
    n_f = sum(1 for r in active if r.kind == "filler")
    if active:
        notes.insert(0, f"clean-up: {n_p} pause(s) shortened and {n_f} filler word(s) removed, {removed_f / fps:.1f} s taken out in all")
    real = [j for j in jumps if not j.get("quiet_wide")]
    hidden = sum(1 for j in real if j["hidden"])
    if real and hidden == len(real):
        notes.append(f"all {len(real)} join(s) on the same camera were hidden by cutting to the wide")
    elif real:
        left = ", ".join(f"{j['frame'] / fps:.1f} s" for j in real if not j["hidden"])
        notes.append(f"{hidden} of {len(real)} join(s) on the same camera were hidden by cutting to the wide; "
                     f"{len(real) - hidden} stay as jump cuts, at {left[:160]} of the interview: look at them")
    stats.update(pauses=n_p, removed_s=round(removed_f / fps, 2))
    return {"level": level, "fillers_on": bool(fillers), "items": items, "removed_s": round(removed_f / fps, 2), "pauses": n_p,
            "fillers": n_f, "filler_stats": stats["fillers"], "jump_cuts": jumps, "notes": notes}


def programme_starts(decisions, fps: float) -> list[float]:
    """Where each decision starts in the finished programme (seconds), counting only the frames that stay."""
    t, out = 0, []
    for d in decisions:
        out.append(round(t / fps, 3))
        t += d.length
    return out
