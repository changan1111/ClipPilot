"""Rules that choose which camera is on air at each moment: audio-follow and patterns.

Both work on the timeline of a MultiCam and return Decisions (origin "auto" or "pattern") plus plain-language notes.
Both obey the same shot limits (`ShotRules.min_seconds`, `max_seconds`) and use only cameras that are confirmed and have
picture for the frames in question. The editor's manual overrides (MultiCam.override) are laid over the result afterwards
and always win.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import numpy as np

from .editintel import analyse, balance, runs_of, snap_to_pauses
from .multicam import Decision, MultiCam, MultiCamError

FLOOR_DB = -120.0


@dataclass(frozen=True)
class ShotRules:
    min_seconds: float = 2.0          # no shot shorter than this (unless nothing else can cover it)
    max_seconds: float = 12.0         # no shot longer than this: the rule cuts away to another camera
    switch_db: float = 6.0            # audio-follow: another camera must be this much louder to take over ...
    hold_seconds: float = 0.4         # ... for at least this long
    smooth_seconds: float = 0.3       # loudness is averaged over this long before comparing
    silence_db: float = -50.0         # audio-follow: if every camera is quieter than this, show `wide`
    wide: str | None = None           # the camera to show when nobody is speaking (None = stay on the current one)
    balance: bool = True              # compare each mic with its own normal speaking level, not with another mic's gain
    snap_seconds: float = 0.8         # move a switch into a pause that is within this long of it (0 = off)
    lead_seconds: float = 0.12        # ... and put it this long before the pause ends, just before the next person speaks
    min_pause_seconds: float = 0.2    # a pause must last this long to cut in
    cutaway_seconds: float = 3.0      # a speaker's answer longer than max_seconds is broken by a cutaway this long (0 = cut it in halves)
    cutaway_prefer: tuple = ()        # cameras that cut away first (the anchor's reaction shot), when they are not the one speaking
    overlap_wide: bool = False        # audio-follow: show `wide` while two or more people talk over each other (needs a wide camera)
    overlap_db: float = 8.0           # ... a mic counts as speaking when it is within this many dB of its own normal speaking level
    overlap_seconds: float = 2.0      # ... and the overlap must last this long (a short interruption stays on the speaker)
    overlap_max_share: float = 0.35   # ... if the overlap covers more of the programme than this, the mics are not separating the speakers: rule not used

    def check(self) -> None:
        if self.min_seconds <= 0 or self.max_seconds <= 0:
            raise MultiCamError("shot lengths must be more than zero")
        if self.max_seconds < 2 * self.min_seconds:
            raise MultiCamError("the longest shot must be at least twice the shortest, or a long shot cannot be split "
                                "into legal pieces")


@dataclass
class RuleResult:
    decisions: list[Decision]
    notes: list[str]
    snaps: list = field(default_factory=list)    # one record per camera switch: whether it was cut in a pause
    words: dict = field(default_factory=dict)    # what the speech-timing step did: {"checked": n, "moved": m, "no_gap": k}


def _frames(mc: MultiCam, seconds: float) -> int:
    return max(1, mc.frame_rate.seconds_to_frames(Fraction(str(seconds)), "round"))


# --- loudness of each camera's own microphone, on the timeline ------------------------------------------

def envelopes_from_cache(mc: MultiCam, cache_root, lo: int, hi: int) -> dict[str, list[float]]:
    """Loudness in dB of each camera's sound for every timeline frame in [lo, hi), placed with the camera's offset.
    Frames the camera's sound does not cover are FLOOR_DB. Uses the 8 kHz sync copy of each clip in the cache."""
    from .sync import read_wav_mono
    out = {}
    for cam in mc.cameras():
        s = mc.sources[cam]
        wav = Path(cache_root) / s.key / "sync_8k.wav"
        if not wav.is_file():
            raise MultiCamError(f"no sync audio for {cam!r} in the cache ({wav}); conform that clip again")
        x, rate = read_wav_mono(wav)
        win = max(1, int(round(rate / float(mc.fps))))
        t = np.arange(lo, hi, dtype=np.float64)
        start = np.floor(t * rate / float(mc.fps) + s.offset_samples * rate / mc.sample_rate + 0.5).astype(np.int64)
        csum = np.concatenate([[0.0], np.cumsum(x.astype(np.float64) ** 2)])
        a, b = np.clip(start, 0, len(x)), np.clip(start + win, 0, len(x))
        n = b - a
        power = (csum[b] - csum[a]) / np.maximum(n, 1)
        db = 10 * np.log10(power + 1e-12)
        db[n < win // 2] = FLOOR_DB
        out[cam] = np.maximum(db, FLOOR_DB).tolist()
    return out


# --- shared shot-length rules ---------------------------------------------------------------------------

def _runs(choice: list, lo: int) -> list[list]:
    runs, start = [], 0
    for i in range(1, len(choice) + 1):
        if i == len(choice) or choice[i] != choice[start]:
            if choice[start] is not None:
                runs.append([lo + start, lo + i, choice[start]])
            start = i
    return runs


def _split_long(a: int, b: int, max_f: int, min_f: int, cut_f: int) -> list[tuple[int, int, bool]]:
    """Break a long shot [a, b) into [(first, end, is_cutaway)]: the speaker for up to max_f, then a short cutaway of cut_f, then back to
    the speaker. Every piece stays at least min_f; the speaker's pieces stay at most max_f."""
    cut_f = max(cut_f, min_f)
    pieces, pos = [], a
    while b - pos > max_f:
        spk, remaining = max_f, b - pos
        cut = min(cut_f, remaining - spk)
        if cut < min_f:                                          # too little left for a cutaway of the minimum: shorten the speaker
            spk, cut = remaining - min_f, min_f
        rest = remaining - spk - cut
        if 0 < rest < min_f:                                     # the tail would be too short: take it from the speaker's piece
            spk -= min_f - rest
        pieces += [(pos, pos + spk, False), (pos + spk, pos + spk + cut, True)]
        pos += spk + cut
    if pos < b:
        pieces.append((pos, b, False))
    return pieces


def _enforce(runs, ok, cams, min_f: int, max_f: int, mean_level=None, merge_same: bool = True, notes=None,
             cutaway_f: int | None = None) -> list[list]:
    """Absorb too-short runs into a neighbour, then cut too-long runs into pieces that alternate with another camera. With
    `cutaway_f` the other camera is only a short cutaway (the speaker comes back); without it the run is cut into equal pieces."""
    notes = notes if notes is not None else []
    changed = True
    while changed and len(runs) > 1:
        changed = False
        for i, r in enumerate(runs):
            if r[1] - r[0] >= min_f:
                continue
            prev = runs[i - 1] if i else None
            nxt = runs[i + 1] if i + 1 < len(runs) else None
            options = [n for n in (prev, nxt) if n is not None and (n[1] == r[0] or n[0] == r[1]) and ok(n[2], r[0], r[1])]
            if not options:
                continue
            n = max(options, key=lambda n: n[1] - n[0])
            if n is prev:
                prev[1] = r[1]
            else:
                nxt[0] = r[0]
            del runs[i]
            changed = True
            break
    if merge_same:
        merged = []
        for r in runs:
            if merged and merged[-1][2] == r[2] and merged[-1][1] == r[0]:
                merged[-1][1] = r[1]
            else:
                merged.append(list(r))
        runs = merged
    out = []
    for a, b, cam in runs:
        if b - a <= max_f or not merge_same:
            out.append([a, b, cam])
            continue
        if cutaway_f:
            plan = _split_long(a, b, max_f, min_f, cutaway_f)
        else:
            n = math.ceil((b - a) / max_f)
            bounds = [a + ((b - a) * k) // n for k in range(n + 1)]
            plan = [(bounds[k], bounds[k + 1], k % 2 == 1) for k in range(n)]
        pieces = []
        for pa, pb, is_cutaway in plan:
            c = cam
            if is_cutaway:
                others = [o for o in sorted(cams) if o != cam and ok(o, pa, pb)]
                if others:
                    c = max(others, key=lambda o: (mean_level(o, pa, pb), o)) if mean_level else others[0]
            pieces.append([pa, pb, c])
        merged = [pieces[0]]
        for p in pieces[1:]:
            if merged[-1][2] == p[2]:
                merged[-1][1] = p[1]
            else:
                merged.append(p)
        if any(p[1] - p[0] > max_f for p in merged):
            notes.append(f"frames {a}-{b}: no other camera could cover part of this long shot of {cam!r}, "
                         "so it stays longer than the maximum")
        out.extend(merged)
    for r in out:
        if r[1] - r[0] < min_f and len(out) > 1:
            notes.append(f"frames {r[0]}-{r[1]} ({r[2]!r}) is shorter than the minimum shot; no neighbour could cover it")
    return out


# --- audio-follow ---------------------------------------------------------------------------------------

def audio_follow(mc: MultiCam, levels: dict[str, list[float]], lo: int, hi: int, rules: ShotRules | None = None,
                 refine=None) -> RuleResult:
    """Show the camera whose own microphone is loudest, with hysteresis and the shot limits.

    `levels[cam]` is the loudness in dB of that camera's sound for each timeline frame in [lo, hi)
    (see envelopes_from_cache). A camera takes over only when it is `switch_db` louder than the current one for `hold_seconds`.
    When every camera is below `silence_db`, `rules.wide` is shown (if set)."""
    rules = rules or ShotRules()
    rules.check()
    n = hi - lo
    if n <= 0:
        raise MultiCamError("the range to cover is empty")
    cams = [c for c in mc.cameras() if c in levels]
    if not cams:
        raise MultiCamError("no camera has a loudness measurement")
    if rules.wide is not None and rules.wide not in mc.cameras():
        raise MultiCamError(f"the wide camera {rules.wide!r} is not a camera of this project")
    for c in cams:
        if len(levels[c]) != n:
            raise MultiCamError(f"loudness for {c!r} has {len(levels[c])} values, expected {n}")
    sm = _frames(mc, rules.smooth_seconds)
    hold_f, min_f, max_f = _frames(mc, rules.hold_seconds), _frames(mc, rules.min_seconds), _frames(mc, rules.max_seconds)
    kern = np.ones(sm) / sm
    L = {c: np.convolve(np.pad(np.asarray(levels[c], float), (sm // 2, sm - 1 - sm // 2), mode="edge"), kern, mode="valid")
         for c in cams}
    Lb, dead = (L, [])
    if rules.balance:
        Lb, _norm, dead = balance(L, rules.silence_db)
    elig = {}
    for c in cams:
        plo, phi = mc.picture_coverage(c)
        ok_c = mc.sources[c].confirmed
        elig[c] = np.array([ok_c and plo <= lo + i < phi for i in range(n)])

    choice, cur, pend = [None] * n, None, None
    for i in range(n):
        avail = [c for c in cams if elig[c][i]]
        if not avail:
            cur, pend = None, None
            continue
        wide = rules.wide if rules.wide in avail else None
        # The wide camera does not compete on loudness: its mic hears everybody and is often the loudest, which made
        # the cut stay on the wide shot. It is shown when nobody speaks (or by the wide-every rule), not because it is loud.
        pool = [c for c in avail if c != wide] or avail
        best = max(pool, key=lambda c: (Lb[c][i], c))
        silent = L[best][i] < rules.silence_db
        desired = wide if (silent and wide) else best
        if cur is None or cur not in avail:
            cur, pend = desired, None
        elif desired == cur:
            pend = None
        else:
            margin = float("inf") if (silent and wide) or (cur == wide and not silent) else Lb[desired][i] - Lb[cur][i]
            if margin >= rules.switch_db:
                if pend is None or pend[0] != desired:
                    pend = (desired, i)
                if i - pend[1] + 1 >= hold_f:
                    for k in range(pend[1], i + 1):
                        choice[k] = desired
                    cur, pend = desired, None
            else:
                pend = None
        choice[i] = cur if choice[i] is None else choice[i]
    notes: list[str] = []
    close_cams = [c for c in cams if c != rules.wide]
    if rules.overlap_wide and rules.wide in cams:
        live = [c for c in close_cams if c not in dead]
        if len(live) >= 2:
            talking = sum(((Lb[c] >= -rules.overlap_db) & (L[c] > rules.silence_db)).astype(int) for c in live) >= 2
            need, shown = _frames(mc, rules.overlap_seconds), 0
            stretches = [(a, b) for a, b in runs_of(talking) if b - a >= need]
            share = sum(b - a for a, b in stretches) / n
            if share > rules.overlap_max_share:
                notes.append(f"the microphones pick up two or more people at once for {share:.0%} of the programme, which usually means they do not "
                             "separate the speakers; talking over each other is not shown on the wide camera")
            else:
                for a, b in stretches:
                    span = [k for k in range(a, b) if elig[rules.wide][k]]
                    for k in span:
                        choice[k] = rules.wide
                    shown += 1 if span else 0
                if shown:
                    notes.append(f"{shown} stretch(es) where people talk over each other are shown on the wide camera")
    runs = _runs(choice, lo)

    def mean_level(c, a, b):
        # a long answer is broken up by a cutaway: the listener's close camera, not the wide camera (whose microphone hears everybody
        # and is usually the loudest). The wide shot has its own rules (nobody speaking, wide-every).
        penalty = 1000.0 if c == rules.wide and len(close_cams) >= 2 else 0.0
        bonus = 500.0 if c in rules.cutaway_prefer else 0.0
        return float(np.mean(Lb[c][a - lo:b - lo])) - penalty + bonus
    runs = _enforce(runs, mc.ok, cams, min_f, max_f, mean_level, True, notes,
                    _frames(mc, rules.cutaway_seconds) if rules.cutaway_seconds > 0 else None)
    snaps: list = []
    if rules.snap_seconds > 0 and runs:
        an = analyse({c: levels[c] for c in cams}, lo, hi, float(mc.fps), wide=rules.wide, silence_db=rules.silence_db,
                     min_pause_seconds=rules.min_pause_seconds)     # unsmoothed: the cut must land on the real onset
        runs, snaps = snap_to_pauses(runs, an, mc.ok, min_f, max_f, _frames(mc, rules.snap_seconds), _frames(mc, rules.lead_seconds))
    wstats: dict = {}
    if refine is not None and any(r["cut"] == "during speech" for r in snaps):
        try:                                # speech timing is a help, never a requirement: a failure leaves the flag for a person
            runs, snaps, wstats = refine(runs, snaps, mc.ok, min_f, max_f, float(mc.fps))
        except Exception as e:                                   # noqa: BLE001
            notes.append(f"speech timing could not be used ({e}); the cuts during speech stay flagged")
    for c in dead:
        if c != rules.wide:
            notes.append(f"the microphone of camera {c} has no sound at speaking level, so it cannot tell when its person speaks")
    if any(c is None for c in choice):
        notes.append("some frames had no camera with picture and were left out")
    return RuleResult([Decision(a, b, c, "auto") for a, b, c in runs], notes, snaps, wstats)


# --- patterns -------------------------------------------------------------------------------------------

def pattern(mc: MultiCam, steps, lo: int, hi: int, rules: ShotRules | None = None, loop: bool = True) -> RuleResult:
    """A fixed rhythm of shots, e.g. [("A", 4), ("B", 3), ("C", 3)] seconds, repeated across [lo, hi).

    Each step must respect the shot limits. If a camera cannot cover its turn (no picture, not confirmed) the next camera in the
    pattern that can takes the turn, else `rules.wide`, else those frames are left out (and noted)."""
    rules = rules or ShotRules()
    rules.check()
    if hi <= lo:
        raise MultiCamError("the range to cover is empty")
    if not steps:
        raise MultiCamError("a pattern needs at least one step")
    min_f, max_f = _frames(mc, rules.min_seconds), _frames(mc, rules.max_seconds)
    plan = []
    for k, st in enumerate(steps):
        try:
            cam, secs = st
            secs = float(secs)
        except (TypeError, ValueError):
            raise MultiCamError(f"pattern step {k + 1} must be (camera, seconds)") from None
        if cam not in mc.cameras():
            raise MultiCamError(f"pattern step {k + 1}: {cam!r} is not a camera of this project")
        f = _frames(mc, secs)
        if f < min_f or f > max_f:
            raise MultiCamError(f"pattern step {k + 1}: {secs:g} s is outside the shot limits "
                                f"({rules.min_seconds:g}-{rules.max_seconds:g} s)")
        plan.append((cam, f))
    runs, notes, t, k = [], [], lo, 0
    while t < hi:
        if k >= len(plan) and not loop:
            break
        cam, f = plan[k % len(plan)]
        end = min(hi, t + f)
        pick = None
        for j in range(len(plan)):
            c = plan[(k + j) % len(plan)][0]
            if mc.ok(c, t, end):
                pick = c
                break
        if pick is None and rules.wide and mc.ok(rules.wide, t, end):
            pick = rules.wide
        if pick is None:
            notes.append(f"frames {t}-{end}: no camera of the pattern had picture, so these frames are left out")
        else:
            if pick != cam:
                notes.append(f"frames {t}-{end}: {cam!r} had no picture, {pick!r} took its turn")
            if runs and runs[-1][2] == pick and runs[-1][1] == t:
                runs[-1][1] = end
            else:
                runs.append([t, end, pick])
        t, k = end, k + 1
    runs = _enforce(runs, mc.ok, mc.cameras(), min_f, max_f, None, False, notes)
    return RuleResult([Decision(a, b, c, "pattern") for a, b, c in runs], notes)


# --- V3's "wide shot every N seconds" ---------------------------------------------------------------------

def wide_every(mc: MultiCam, decisions: list[Decision], lo: int, every_seconds: float, wide_seconds: float,
               rules: ShotRules | None = None) -> RuleResult:
    """Cut to the wide camera for `wide_seconds` whenever `every_seconds` of close shots have gone by (V3's rule).

    Works on the output of audio_follow or pattern. The wide camera is `rules.wide`. A wide shot is only placed where the
    wide camera is confirmed and has picture; shots stay within the shot limits (a piece before or after a wide shot that
    would be shorter than the minimum is absorbed instead). Anything that cannot be placed is reported in the notes."""
    rules = rules or ShotRules()
    rules.check()
    notes: list[str] = []
    if not every_seconds or every_seconds <= 0:
        return RuleResult(list(decisions), notes)
    wide = rules.wide
    if wide is None or wide not in mc.cameras():
        raise MultiCamError("wide-every needs a wide camera")
    if wide_seconds <= 0:
        raise MultiCamError("the wide shot length must be more than zero")
    every_f, wide_f = _frames(mc, every_seconds), _frames(mc, wide_seconds)
    min_f, max_f = _frames(mc, rules.min_seconds), _frames(mc, rules.max_seconds)
    wide_f = max(min_f, min(wide_f, max_f))
    out: list[list] = []
    since = 0                                    # frames of close shots since the last wide shot (or the start)
    for d in sorted(decisions, key=lambda x: x.in_frame):
        a, b, cam, origin = d.in_frame, d.out_frame, d.camera, d.origin
        if cam == wide:
            out.append([a, b, cam, origin])
            since = 0
            continue
        cursor = a
        while cursor < b:
            due = every_f - since
            if b - cursor <= due:
                out.append([cursor, b, cam, origin])
                since += b - cursor
                break
            split = cursor + max(due, min_f)             # the close shot before the wide one keeps its minimum
            end = min(b, split + wide_f)
            if b - end < min_f:                          # a leftover shorter than the minimum is absorbed by the wide shot
                end = b
            if split >= b or end - split < min_f or end - split > max_f or not mc.ok(wide, split, end):
                if split < b:
                    notes.append(f"frames {split}-{end}: the wide camera could not take a shot here, so it was left out")
                out.append([cursor, b, cam, origin])
                since += b - cursor
                break
            out.append([cursor, split, cam, origin])
            out.append([split, end, wide, origin])
            since, cursor = 0, end
    merged: list[list] = []
    for r in out:
        if merged and merged[-1][2] == r[2] and merged[-1][1] == r[0]:
            merged[-1][1] = r[1]
        else:
            merged.append(r)
    return RuleResult([Decision(a, b, c, o) for a, b, c, o in merged], notes)


def run_wide_every(mc: MultiCam, every_seconds: float, wide_seconds: float, rules: ShotRules | None = None) -> RuleResult:
    """Apply wide_every to the decisions already stored in the project (after run_audio_follow or run_pattern)."""
    rules = rules or ShotRules()
    lo = mc.timeline_range()[0]
    res = wide_every(mc, mc.decisions, lo, every_seconds, wide_seconds, rules)
    mc.decisions = res.decisions
    return res


# --- one call each, storing the result in the project --------------------------------------------------

def run_audio_follow(mc: MultiCam, cache_root, rules: ShotRules | None = None, lo: int | None = None,
                     hi: int | None = None, refine=None) -> RuleResult:
    rules = rules or ShotRules()
    a, b = mc.timeline_range()
    lo, hi = (a if lo is None else lo), (b if hi is None else hi)
    res = audio_follow(mc, envelopes_from_cache(mc, cache_root, lo, hi), lo, hi, rules, refine)
    mc.decisions, mc.min_shot_seconds = res.decisions, rules.min_seconds
    return res


def run_pattern(mc: MultiCam, steps, rules: ShotRules | None = None, lo: int | None = None, hi: int | None = None,
                loop: bool = True) -> RuleResult:
    rules = rules or ShotRules()
    a, b = mc.timeline_range()
    lo, hi = (a if lo is None else lo), (b if hi is None else hi)
    res = pattern(mc, steps, lo, hi, rules, loop)
    mc.decisions, mc.min_shot_seconds = res.decisions, rules.min_seconds
    return res
