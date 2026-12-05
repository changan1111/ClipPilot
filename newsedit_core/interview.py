"""INTERVIEW (multicam) as one automatic step, V3-style: sync the cameras, cut by audio-follow or a pattern, make an edit list.

This sits on the stage 9 MultiCam. It is the hands-off path (the web job and `interview` command); the reviewable path
(confirm each camera's sync on the waveform, fix single shots by hand) is the MultiCam library itself.

Same choices as V3: the first clip is the reference camera, one camera is the WIDE, a pattern such as `1:6, W:4, 2:5` (camera 1 for
6 s, wide 4 s, camera 2 for 5 s, repeating) or none for audio-follow (cut to the camera whose mic is loudest), and "cameras
started together" to skip the audio sync. A camera whose audio cannot be matched with confidence is NOT cut in silently:
the step stops and names it unless `accept_sync` says to continue (then it is cut as if it started with the reference).
Different from V3: shot limits and the loudness switch come from stage 9's rules (2-12 s, 6 dB for 0.4 s), the wide shot is shown while
nobody speaks, and V3's "wide shot every N seconds" rule is available on top of it (`wide_every`, `wide_len`; off by default,
V3's own values were 20 and 4), and a recorder can be named as the sound source.
"""
from __future__ import annotations

import re
from pathlib import Path

from .autocut import source_ids
from .config import ProjectConfig
from .audioclip import conform_for_audio
from .conform import conform
from .multicam import MultiCam, MultiCamError, sync_sources
from .editintel import analyse, explain, summarise
from .multicam_rules import ShotRules, envelopes_from_cache, run_audio_follow, run_pattern, run_wide_every
from .plan import EDL, PlanError
from . import cleanup


WIDE_SHARE_LIMIT = 0.6        # audio-follow may show the wide camera for at most this share of the programme
SPEECH_SHARE_MIN = 0.4        # the close microphones must show speech for at least this share of the programme, or they cannot tell
ROTATE_CLOSE_SECONDS = 6.0    # the rotation used instead: this long on each close camera ...
ROTATE_WIDE_SECONDS = 4.0     # ... then this long on the wide camera


class SyncNeedsConfirm(PlanError):
    """Some cameras could not be matched with confidence. `weak` = {camera name: match ratio or None}."""
    def __init__(self, weak: dict):
        self.weak = weak
        names = ", ".join(weak)
        super().__init__(f"Could not match the audio of: {names}. Cut anyway as if they all started at the same moment "
                         "(accept_sync), or tick 'cameras started together' if they did.")


def parse_pattern(text: str, cameras: list[str], wide: str) -> list[tuple[str, float]] | None:
    """'1:6, W:4, 2:5' -> [(cam1, 6), (wide, 4), (cam2, 5)]. Camera numbers count from 1 in the order the clips were given.
    None for an empty pattern; PlanError for one that cannot be read."""
    if not text or not str(text).strip():
        return None
    steps = []
    for tok in re.split(r"[,\s]+", str(text).strip()):
        if not tok:
            continue
        m = re.match(r"^([wW]|\d+)[:xX](\d+(?:\.\d+)?)$", tok)
        if not m:
            raise PlanError(f"pattern step {tok!r} is not like 1:6 or W:4")
        who, sec = m.group(1), float(m.group(2))
        if sec <= 0:
            raise PlanError(f"pattern step {tok!r} must be more than zero seconds")
        if who.lower() == "w":
            if wide is None:
                raise PlanError(f"pattern step {tok!r}: there is no wide camera (every camera is a close camera)")
            steps.append((wide, sec))
        else:
            i = int(who) - 1
            if not 0 <= i < len(cameras):
                raise PlanError(f"pattern step {tok!r}: there is no camera {who} (there are {len(cameras)})")
            steps.append((cameras[i], sec))
    if not steps:
        raise PlanError("the pattern is empty")
    return steps


def plan_interview(title: str, files, cache, cfg: ProjectConfig | None = None, *, recorder=None, wide: int = 0,
                   pattern: str = "", insync: bool = False, accept_sync: bool = False, seconds: float | None = None,
                   progress=None, wide_every: float = 0.0, wide_len: float = 4.0, words: bool = True,
                   transcribe=None, tighten: str = "off", fillers: bool = False, cleanup_skip=(), anchors=()) -> tuple[EDL, dict]:
    """-> (edit list, info). info: mode ('audio-follow' or 'pattern'), offsets_ms, ratios, weak, notes, cameras, cleanup (V6.3).
    `tighten` ('off', 'gentle', 'standard', 'tight') shortens long pauses and `fillers` removes filler words: see cleanup.py. Every removal
    is listed in info['cleanup']['items'] and any of them can be kept by giving its id in `cleanup_skip`."""
    tighten = cleanup.check_level(tighten)
    cleaning = tighten != "off" or bool(fillers)
    cfg = cfg or ProjectConfig()
    files = [str(f) for f in files]
    if len(files) < 2:
        raise PlanError("interview needs at least 2 camera files")
    if not -1 <= wide < len(files):
        raise PlanError(f"the wide camera must be 1 to {len(files)}, or none")
    anchors = sorted({int(a) for a in anchors})
    if any(not 0 <= a < len(files) for a in anchors) or (wide >= 0 and wide in anchors):
        raise PlanError("an anchor must be one of the cameras, and not the wide camera")
    ids = source_ids(files)
    cams = [ids[f] for f in files]
    mc = MultiCam(title, cfg.fps)
    results = {}
    for n, f in enumerate(files):
        if progress:
            progress("conform", n, len(files))
        results[ids[f]] = conform(f, cache, cfg)
        mc.add_source(ids[f], results[ids[f]], cfg, reference=(n == 0), audio=(n == 0 and recorder is None))
    if recorder is not None:
        rec = conform_for_audio(recorder, cache, cfg)
        mc.add_source("recorder", rec, cfg, audio=True)
        results["recorder"] = rec
        mc.confirm("recorder") if insync else None

    weak: dict = {}
    ratios: dict = {}
    targets = {i: results[i] for i in cams[1:]}
    if recorder is not None and not insync:
        targets["recorder"] = results["recorder"]
    if insync:
        for i in targets:
            mc.set_offset(i, 0, confirm=True)
    else:
        data = sync_sources(results[cams[0]], targets, cfg,
                            progress=(lambda st, d, t, who="": progress(st, d, t)) if progress else None)
        for i, rv in data.items():
            mc.apply_sync(i, rv)
            ratios[i] = rv.get("ratio")
            if not rv["confident"]:
                weak[i] = rv.get("ratio")
        if weak and not accept_sync:
            raise SyncNeedsConfirm(weak)
        for i in weak:                                          # accepted: cut as if it started with the reference
            mc.set_offset(i, 0, confirm=True)
    wide_id = cams[wide] if wide >= 0 else None           # None: every camera is a close camera (no wide shot)
    anchor_ids = tuple(cams[a] for a in anchors)
    steps = parse_pattern(pattern, cams, wide_id)
    lo, hi = mc.timeline_range()
    if hi <= lo:
        raise MultiCamError("the cameras and sound do not overlap, so there is nothing to cut")
    want_frames = None
    if seconds:
        want_frames = mc.frame_rate.seconds_to_frames(seconds, "round")
        hi = min(hi, lo + want_frames)
        if cleaning:                                            # work on a longer stretch: what is taken out is made up from later in the interview
            hi = min(mc.timeline_range()[1], hi + mc.frame_rate.seconds_to_frames(0.45 * float(seconds) + 6, "round"))
    if steps:
        lo_s, hi_s = min(s for _, s in steps), max(s for _, s in steps)
        rules = ShotRules(min_seconds=min(1.0, lo_s), max_seconds=max(12.0, hi_s, 2 * min(1.0, lo_s)), wide=wide_id, cutaway_prefer=anchor_ids)
        res = run_pattern(mc, steps, rules, lo, hi)
        mode = "pattern"
    else:
        rules = ShotRules(wide=wide_id, cutaway_prefer=anchor_ids, overlap_wide=wide_id is not None)
        refine, why, speech = None, "", None
        if words:                                   # light local speech timing for cuts that could only fall during speech
            from . import words as speech
            if transcribe is not None or speech.available():
                refine = speech.make_refiner(mc, cache, transcribe)
            else:
                why = speech.why_unavailable()
        try:
            res = run_audio_follow(mc, cache, rules, lo, hi, refine)
        finally:
            if refine is not None and transcribe is None:
                speech.release()
        mode = "audio-follow"
        if res.words:
            res.notes.append(f"speech timing (light local model): {res.words['checked']} cut(s) that fell during speech looked at, "
                             f"{res.words['moved']} moved between words")
        elif why and any(r["cut"] == "during speech" for r in res.snaps):
            res.notes.append(f"{sum(1 for r in res.snaps if r['cut'] == 'during speech')} cut(s) fall during speech; {why}, so they "
                             "stay flagged for a person to look at")
        close = [c for c in cams if c != wide_id]
        total = sum(d.out_frame - d.in_frame for d in mc.decisions) or 1
        wide_share = sum(d.out_frame - d.in_frame for d in mc.decisions if d.camera == wide_id) / total
        speech_share = _close_speech_share(mc, cache, lo, hi, wide_id, rules)
        useless = speech_share is not None and speech_share < SPEECH_SHARE_MIN
        if close and (useless or wide_share > WIDE_SHARE_LIMIT):
            # Safety rule: audio-follow needs the close microphones to say who is speaking. If they show speech for only a small share of
            # the programme (silent, dead, or far too quiet), or the wide shot ended up on screen for most of it, they told it nothing.
            # Rotate instead, and say so.
            steps = [(c, ROTATE_CLOSE_SECONDS) for c in close] + ([(wide_id, ROTATE_WIDE_SECONDS)] if wide_id else [])
            rules = ShotRules(min_seconds=1.0, max_seconds=12.0, wide=wide_id, cutaway_prefer=anchor_ids)
            res = run_pattern(mc, steps, rules, lo, hi)
            mode = "pattern"
            why_rot = (f"the close cameras' microphones show speech for only {speech_share:.0%} of the programme" if useless
                       else f"audio-follow kept the wide camera on screen for {wide_share:.0%} of the programme")
            res.notes.append(f"{why_rot}, so they cannot be telling the speakers apart; cut as a rotation instead "
                             f"({ROTATE_CLOSE_SECONDS:g} s on each close camera" + (f", {ROTATE_WIDE_SECONDS:g} s wide" if wide_id else "") + "). "
                             "Check the sound on the close cameras, or give a pattern.")
        elif wide_every and wide_id:                            # V3's rule, opt-in: a wide shot every N seconds
            res.notes.extend(run_wide_every(mc, float(wide_every), float(wide_len), rules).notes)
    clean = None
    if cleaning:
        try:
            clean = cleanup.apply(mc, cache, lo, hi, wide=wide_id, silence_db=rules.silence_db, min_shot_seconds=rules.min_seconds,
                                  level=tighten, fillers=bool(fillers), transcribe=transcribe, skip=cleanup_skip, want_frames=want_frames,
                                  progress=progress)
            res.notes.extend(clean["notes"])
        except Exception as e:                                  # noqa: BLE001 - the clean-up must never stop the plan
            res.notes.append(f"the clean-up could not be made ({type(e).__name__}: {e}); the interview is cut without it")
            if want_frames is not None:
                mc.decisions = cleanup.trim_programme(mc.decisions, want_frames)
    log, checks = _explain_plan(mc, cache, lo, hi, wide_id, mode, rules, res.snaps, res.notes)
    if clean is not None and log and len(log) == len(mc.decisions):
        starts = cleanup.programme_starts(mc.decisions, float(mc.fps))
        open_jumps = {j["frame"] for j in clean["jump_cuts"] if not j["hidden"]}
        hidden = {j["frame"] for j in clean["jump_cuts"] if j["by"]}
        for e, d, t in zip(log, mc.decisions, starts):
            e["programme_from_s"] = t                          # where this shot is in the cleaned programme (from_s is the interview's own time)
            if d.in_frame in open_jumps:
                e["review"] = True
                e["doubts"] = list(e.get("doubts") or []) + ["jump cut on the same camera after a pause or filler was taken out"]
            elif d.in_frame in hidden:
                e["reason"] += " (a pause or filler was taken out just before; the jump is hidden by cutting to the wide)"
    edl = mc.compile()
    info = {"mode": mode, "cameras": cams, "wide": wide_id, "weak": weak, "ratios": ratios, "notes": list(res.notes),
            "anchors": list(anchor_ids), "offsets_ms": {i: round(mc.sources[i].offset_samples * 1000 / mc.sample_rate, 1) for i in targets},
            "decisions": log, "checks": checks, "words": dict(res.words), "cleanup": clean}
    return edl, info


def _close_speech_share(mc, cache, lo, hi, wide_id, rules) -> float | None:
    """The share of the programme in which some close microphone is at its own speaking level; None when it cannot be measured."""
    try:
        levels = envelopes_from_cache(mc, cache, lo, hi)
        an = analyse(levels, lo, hi, float(mc.fps), wide=wide_id, silence_db=rules.silence_db, min_pause_seconds=rules.min_pause_seconds)
    except Exception:                                           # noqa: BLE001 - a measurement that fails must not change the cut
        return None
    return 0.0 if an.quiet is None else float(1.0 - an.quiet.mean())


def _explain_plan(mc, cache, lo, hi, wide_id, mode, rules, snaps, notes) -> tuple[list[dict], dict]:
    """The reason, evidence and confidence for every shot, and the checks a reviewer reads first. Explaining a plan must never
    stop it from being made: a failure here is reported as a note."""
    try:
        levels = envelopes_from_cache(mc, cache, lo, hi)
        an = analyse(levels, lo, hi, float(mc.fps), wide=wide_id, silence_db=rules.silence_db,
                     min_pause_seconds=rules.min_pause_seconds)
        log = explain(mc.decisions, an, wide=wide_id, mode=mode, snap_records=snaps)
        checks = summarise(log)
        review = [f"{e['from_s']:g} s" for e in log if e["review"]][:6]
        notes.append(f"checks: {checks['cuts']} cut(s), {checks['cuts_in_pause']} in a pause, {checks['cuts_between_words']} between "
                     f"words, {checks['cuts_same_speaker']} while the same person speaks (shot-length rule), "
                     f"{checks['cuts_during_speech']} during speech; average confidence {checks['average_confidence']:.2f}"
                     + (f"; look at the shot(s) at {', '.join(review)}" if review else "; nothing flagged for review"))
        return log, checks
    except Exception as e:                                      # noqa: BLE001
        notes.append(f"the explanation of the cuts could not be made ({e})")
        return [], {}
