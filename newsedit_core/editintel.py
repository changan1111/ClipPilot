"""Editing intelligence, stage 1: who is speaking, where the pauses are, and why each cut was made.

No models and no network: only measurements of each camera's own microphone (numpy). The same measurements feed
  * level balancing   - every mic is compared against its own normal speaking level, not against another mic's gain;
  * a speech map      - a close mic is "speaking" when it is near its own speaking level; bleed from another person is far below;
  * pause snapping    - a camera switch is moved into the nearest pause, just before the next person speaks;
  * a decision log    - every shot gets a reason, evidence, a confidence and a review flag, so any cut can be challenged
                        by a person or by a check, and the same input always gives the same log.
A speech recogniser (word times) can later replace the energy-based speech map through `spans_to_mask`: the rest does not change.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

FLOOR_DB = -120.0            # same floor as multicam_rules.envelopes_from_cache
SPEECH_REL_DB = 12.0         # a mic is speaking when within this many dB of its own normal speaking level
DEAD_MARGIN_DB = 8.0         # a mic whose normal speaking level is not this far above silence_db is treated as dead
LOW_CONFIDENCE = 0.55        # below this a shot is flagged for a person to look at


def speaking_level(db: np.ndarray, silence_db: float) -> float | None:
    """A mic's normal speaking level: the 90th percentile of its own sound above silence. None = nothing to measure."""
    live = db[db > silence_db]
    if live.size < 5:
        return None
    return float(np.percentile(live, 90))


def balance(levels: dict[str, np.ndarray], silence_db: float) -> tuple[dict[str, np.ndarray], dict[str, float | None], list[str]]:
    """-> (balanced levels, normal speaking level per camera, dead cameras).
    Balanced = level minus the mic's own speaking level, so 0 dB means "speaking normally" on every mic. A dead mic (no
    sound at speaking level) is left as measured, so it can never win a comparison."""
    out, norm, dead = {}, {}, []
    for c, db in levels.items():
        p = speaking_level(db, silence_db)
        norm[c] = p
        if p is None or p < silence_db + DEAD_MARGIN_DB:
            out[c] = db.copy()
            dead.append(c)
        else:
            out[c] = db - p
    return out, norm, dead


def spans_to_mask(spans, lo: int, n: int, fps: float) -> np.ndarray:
    """Seconds spans [(start, end), ...] on the timeline (e.g. from a speech recogniser) -> a boolean per frame of [lo, lo+n)."""
    m = np.zeros(n, dtype=bool)
    for a, b in spans:
        i, j = int(round(a * fps)) - lo, int(round(b * fps)) - lo
        m[max(0, i):max(0, min(n, j))] = True
    return m


def runs_of(mask: np.ndarray, value: bool = True) -> list[tuple[int, int]]:
    """[(first, end), ...] index runs where mask == value."""
    out, start = [], None
    for i, v in enumerate(mask.tolist() + [not value]):
        if v == value and start is None:
            start = i
        elif v != value and start is not None:
            out.append((start, i))
            start = None
    return out


@dataclass
class Analysis:
    lo: int
    n: int
    fps: float
    balanced: dict[str, np.ndarray]
    norm: dict[str, float | None]
    dead: list[str]
    close: list[str]                      # the cameras whose mic says who is speaking (everything except the wide camera)
    speaking: dict[str, np.ndarray]       # per close camera, per frame
    quiet: np.ndarray | None              # per frame: nobody speaking (None when no close mic can tell)
    pauses: list[tuple[int, int]]         # timeline frames [first, end) of pauses long enough to cut in

    def any_speech(self) -> np.ndarray | None:
        if not self.close:
            return None
        return np.any([self.speaking[c] for c in self.close], axis=0)


def analyse(levels: dict[str, list[float]], lo: int, hi: int, fps: float, *, wide: str | None = None, silence_db: float = -50.0,
            smooth_frames: int = 1, min_pause_seconds: float = 0.2, speech_spans: dict | None = None) -> Analysis:
    """Measure a programme. `levels[cam]` = dB per timeline frame of [lo, hi). `speech_spans[cam]` (seconds) overrides the
    energy-based speech map for that camera (e.g. word times from a speech recogniser)."""
    n = hi - lo
    sm = max(1, int(smooth_frames))
    arr = {}
    for c, v in levels.items():
        a = np.asarray(v, dtype=float)
        if sm > 1:
            a = np.convolve(np.pad(a, (sm // 2, sm - 1 - sm // 2), mode="edge"), np.ones(sm) / sm, mode="valid")
        arr[c] = a
    bal, norm, dead = balance(arr, silence_db)
    close = [c for c in arr if c != wide and c not in dead]
    speaking = {}
    for c in close:
        if speech_spans and c in speech_spans:
            speaking[c] = spans_to_mask(speech_spans[c], lo, n, fps)
        else:
            speaking[c] = (bal[c] >= -SPEECH_REL_DB) & (arr[c] > silence_db)
    quiet = None
    pauses: list[tuple[int, int]] = []
    if close:
        quiet = ~np.any([speaking[c] for c in close], axis=0)
        mp = max(1, int(round(min_pause_seconds * fps)))
        pauses = [(lo + a, lo + b) for a, b in runs_of(quiet) if b - a >= mp]
    return Analysis(lo, n, fps, bal, norm, dead, close, speaking, quiet, pauses)


def speakers_around(an: Analysis, frame: int, fps: float, seconds: float = 0.3) -> str | None:
    """The one person who is speaking both just before and just after `frame`, or None (nobody, two people, or a change)."""
    w = max(2, int(round(seconds * fps)))
    i = frame - an.lo
    if i - w < 0 or i + w > an.n or not an.close:
        return None
    before = {c for c in an.close if an.speaking[c][i - w:i].mean() > 0.5}
    after = {c for c in an.close if an.speaking[c][i:i + w].mean() > 0.5}
    return next(iter(before)) if before == after and len(before) == 1 else None


def _try_move(runs: list[list], i: int, target: int, ok, min_f: int, max_f: int, within: tuple[int, int] | None = None) -> int | None:
    """Move the switch between runs[i] and runs[i+1] to `target` if both shots stay within the shot limits and the cameras have
    picture for the frames that change hands (and, when `within` is given, the final place is still inside it). If the next shot
    would grow past the longest allowed, it is ended earlier instead. -> the final frame, or None when nothing was changed."""
    a, b = runs[i], runs[i + 1]
    nxt = runs[i + 2] if i + 2 < len(runs) else None
    cut = a[1]
    lo_ok, hi_ok = a[0] + min_f, b[1] - min_f
    if lo_ok > hi_ok:
        return None
    target = min(max(target, lo_ok), hi_ok)
    if within is not None and not within[0] <= target < within[1]:
        return None
    covers = ok(a[2], cut, target) if target > cut else (ok(b[2], target, cut) if target < cut else True)
    if not covers or target - a[0] > max_f:
        return None
    end = b[1]
    if end - target > max_f:                                    # the next shot grew past the longest allowed: end it earlier
        end = target + max_f
        if nxt is None or end - target < min_f or nxt[1] - end > max_f or not ok(nxt[2], end, b[1]):
            return None
    a[1] = b[0] = target
    if end != b[1]:
        b[1] = nxt[0] = end
    return target


def union_gaps(words: list[tuple[float, float]], start_s: float, end_s: float, min_gap_s: float) -> list[tuple[float, float]]:
    """Gaps (seconds) inside [start_s, end_s] where nobody is saying a word, from the words of everyone concerned. A gap that touches
    the edge of the window is not a real pause (the window just stops there), so it is left out."""
    spans = sorted((max(a, start_s), min(b, end_s)) for a, b in words if b > start_s and a < end_s)
    gaps, cur = [], start_s
    for a, b in spans:
        if a - cur >= min_gap_s and cur > start_s:
            gaps.append((cur, a))
        cur = max(cur, b)
    return gaps


def refine_with_words(runs: list[list], records: list[dict], fps: float, ok, min_f: int, max_f: int, words_for, *, window_s: float = 1.5,
                      reach_s: float = 1.0, min_gap_s: float = 0.06, lead_s: float = 0.05, limit: int = 12) -> tuple[list[list], list[dict], dict]:
    """For each switch that could only be placed during speech, ask `words_for(cam_before, cam_after, first_frame, end_frame)` for the
    words said around it (seconds on the timeline) and move the switch into the nearest gap between words, just before the next word.
    -> (runs, records, {"checked": n, "moved": m, "no_gap": k})."""
    runs = [list(r) for r in runs]
    stats = {"checked": 0, "moved": 0, "no_gap": 0}
    for rec in records:
        if rec["cut"] != "during speech" or stats["checked"] >= limit:
            continue
        i = next((k for k in range(len(runs) - 1) if runs[k][1] == rec["frame"] and runs[k][2] != runs[k + 1][2]), None)
        if i is None:
            continue
        cut, w = rec["frame"], int(round(window_s * fps))
        words = words_for(runs[i][2], runs[i + 1][2], cut - w, cut + w)
        stats["checked"] += 1
        if not words:
            stats["no_gap"] += 1
            continue
        t0, t1, t_cut = (cut - w) / fps, (cut + w) / fps, cut / fps
        near = sorted((max(g0 - t_cut, t_cut - g1, 0.0), g0, g1) for g0, g1 in union_gaps(words, t0, t1, min_gap_s)
                      if max(g0 - t_cut, t_cut - g1, 0.0) <= reach_s)
        moved = False
        for _, g0, g1 in near:
            target = int(round(min(max(g1 - lead_s, g0), g1) * fps))
            final = _try_move(runs, i, target, ok, min_f, max_f, within=(int(round(g0 * fps)), int(round(g1 * fps))))
            if final is not None:
                rec.update(frame=final, moved_frames=final - cut, cut="between words (speech timing)")
                stats["moved"] += 1
                moved = True
                break
        if not moved:
            stats["no_gap"] += 1
    return runs, records, stats


def snap_to_pauses(runs: list[list], an: Analysis, ok, min_f: int, max_f: int, window_f: int, lead_f: int) -> tuple[list[list], list[dict]]:
    """Move each camera switch into the nearest pause (within `window_f` frames), `lead_f` frames before the pause ends, i.e.
    just before the next person speaks. A switch that cannot be moved without breaking the shot limits, or that has no pause
    near it, stays and is reported as cut "during speech". -> (runs, one record per switch)."""
    runs = [list(r) for r in runs]
    records = []
    for i in range(len(runs) - 1):
        a, b = runs[i], runs[i + 1]
        if a[2] == b[2]:
            continue
        cut = a[1]
        rec = {"frame": cut, "cut": "during speech", "moved_frames": 0}
        who = speakers_around(an, cut, an.fps)
        if who is not None:                                      # one person keeps speaking across the cut: a cutaway or its return
            rec["cut"] = "same speaker continues"
            records.append(rec)
            continue
        near = [(max(ps - cut, cut - pe + 1, 0), ps, pe) for ps, pe in an.pauses if ps <= cut + window_f and pe >= cut - window_f]
        if an.quiet is None:
            rec["cut"] = "no microphone could tell"
        elif near:
            _, ps, pe = min(near)
            target = min(max(pe - lead_f, ps), pe - 1)
            final = _try_move(runs, i, target, ok, min_f, max_f, within=(ps, pe))
            if final is not None:
                rec.update(frame=final, moved_frames=final - cut, cut="in a pause" if final == cut else "moved into a pause")
            elif ps <= cut < pe:
                rec["cut"] = "in a pause"
        records.append(rec)
    return runs, records


def explain(decisions, an: Analysis, *, wide: str | None, mode: str, snap_records=None) -> list[dict]:
    """One entry per shot: what is on screen, why, the evidence, a confidence 0..1 and whether a person should look at it."""
    snaps = {r["frame"]: r for r in (snap_records or [])}
    log = []
    prev = None
    for d in decisions:
        a, b = d.in_frame - an.lo, d.out_frame - an.lo
        a, b = max(0, a), min(an.n, b)
        if b <= a:
            continue
        seg = slice(a, b)
        secs = (b - a) / an.fps
        ev: dict = {}
        flag = False
        if mode == "pattern":
            reason, conf = "fixed pattern or rotation (not decided by sound)", 0.75
        elif d.camera == wide:
            qs = float(an.quiet[seg].mean()) if an.quiet is not None else 0.0
            ev["nobody_speaking_share"] = round(qs, 2)
            talking = np.sum([an.speaking[c][seg] for c in an.close], axis=0) if an.close else None
            over = float((talking >= 2).mean()) if talking is not None and len(talking) else 0.0
            ev["talking_over_share"] = round(over, 2)
            if over >= 0.4:
                reason, conf = "wide shot: people are talking over each other", 0.8
            elif qs >= 0.5:
                reason, conf = "wide shot: nobody is speaking", min(1.0, 0.6 + qs * 0.4)
            else:
                reason, conf = "wide cover shot while someone speaks (wide-every rule or the longest-shot limit)", 0.7
        elif d.camera in an.close:
            own = an.speaking[d.camera][seg]
            others = [an.speaking[c][seg] for c in an.close if c != d.camera]
            anyone = own | (np.any(others, axis=0) if others else np.zeros_like(own))
            own_share = float(own.mean())
            overlap = float((own & np.any(others, axis=0)).mean()) if others else 0.0
            if anyone.any() and others:
                rival = np.max([an.balanced[c][a:b] for c in an.close if c != d.camera], axis=0)
                lead = an.balanced[d.camera][a:b] - rival
                loudest = float((lead[anyone] > 0).mean())
                margin = float(np.mean(lead[anyone]))
            elif anyone.any():
                loudest, margin = 1.0, 12.0
            else:
                loudest, margin = 0.0, 0.0
            ev.update(own_speaking_share=round(own_share, 2), loudest_share=round(loudest, 2), margin_db=round(margin, 1),
                      both_speaking_share=round(overlap, 2))
            prev_speaks = (prev is not None and prev in an.close and float(an.speaking[prev][seg].mean()) > 0.5)
            if not anyone.any():
                reason, conf = "close shot but nobody is speaking (shot-length limit or no better camera)", 0.3
            elif own_share < 0.2 and prev_speaks:
                reason, conf = "cutaway to the listener: the speaker's shot reached the longest-shot limit", 0.7
                ev["cutaway_from"] = prev
            else:
                conf = loudest * float(np.clip(margin / 10.0, 0.4, 1.0))
                if overlap > 0.3:
                    conf -= 0.2
                reason = "this person is speaking" if loudest >= 0.6 else "close shot, but another camera's mic is as loud for much of it"
        else:
            reason, conf = "this camera's microphone is silent or dead; chosen by the shot rules", 0.3
            if d.camera in an.dead:
                ev["microphone"] = "dead"
        conf = float(np.clip(conf, 0.0, 1.0))
        entry = {"camera": d.camera, "from_s": round(a / an.fps, 2), "to_s": round(b / an.fps, 2), "seconds": round(secs, 2),
                 "reason": reason, "evidence": ev, "confidence": round(conf, 2)}
        prev = d.camera
        cut = snaps.get(d.in_frame)
        if cut:
            entry["cut_in"] = cut["cut"]
            if cut["moved_frames"]:
                entry["cut_moved_ms"] = round(cut["moved_frames"] * 1000 / an.fps)
            if cut["cut"] in ("during speech", "no microphone could tell"):
                flag = True
            if cut["cut"] == "same speaker continues":
                entry["reason"] = entry["reason"] if "cutaway" in entry["reason"] else entry["reason"] + " (cut while the same person speaks: shot-length rule)"
        entry["review"] = bool(flag or conf < LOW_CONFIDENCE)
        log.append(entry)
    return log


def summarise(log: list[dict]) -> dict:
    """The checks a reviewer can read at a glance."""
    cuts = [e for e in log if "cut_in" in e]
    total = sum(e["seconds"] for e in log) or 1.0
    return {"shots": len(log), "cuts": len(cuts),
            "cuts_in_pause": sum(1 for e in cuts if e["cut_in"] in ("in a pause", "moved into a pause")),
            "cuts_between_words": sum(1 for e in cuts if e["cut_in"] == "between words (speech timing)"),
            "cuts_during_speech": sum(1 for e in cuts if e["cut_in"] == "during speech"),
            "cuts_same_speaker": sum(1 for e in cuts if e["cut_in"] == "same speaker continues"),
            "to_review": sum(1 for e in log if e["review"]),
            "average_confidence": round(sum(e["confidence"] * e["seconds"] for e in log) / total, 2)}
