"""The three automatic cut modes from NEWS EDIT PRO V3, as planners that produce an edit list.

    plan_auto_shots   AUTO SHOTS   adaptive, quality-checked, no repeats (3-4 s pieces when there is plenty of material)
    plan_block_split  ONE BLOCK    cut at every shot change, EVERY shot kept at full length, nothing trimmed or dropped
    plan_story_order  STORY ORDER  shots in sequence, each trimmed in proportion to fill the time, never shuffled

The rules and numbers are V3's (planning.py and core.py there), ported rule for rule. What changed:
- Everything ends as whole frames of the project rate, as an edit list (`Segment`s), not seconds on a float timeline.
- Shots come from analyze() on the conformed proxy (scene cuts already found), not a second scene pass.
- Auto Shots shuffles at random in V3. Here the random generator is explicit: pass `seed` and the same material gives the
  same cut every time (no seed: different every time, as in V3).
- Keep ranges are per source id, in frames, from `parse_keep_ranges`.

V3 behaviours kept on purpose (so the output can be compared with V3's), listed in README.md under "V3 quirks".
Nothing here runs ffmpeg except the optional shot probe (luma, sharpness, fingerprint) used by Auto Shots.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from .plan import EDL, PlanError, Segment, merge_touching
from .timebase import FrameRate

MODES = ("auto", "block", "story_order")
STRATEGIES = ("scored", "v54")            # Auto Shots: "scored" = V6 deterministic scoring, "v54" = the original seeded-shuffle planner
DEFAULT_STRATEGY = "scored"               # what the command line, the job queue and the web screen use when nothing is said


@dataclass(frozen=True)
class CutConfig:
    """V3's DEFAULT_CONFIG and constants (core.py). Seconds unless stated."""
    shot_min: int = 3                  # shortest piece / shortest shot worth using
    shot_max: int = 4                  # longest piece when there is plenty of material
    buffer_seconds: int = 10           # added to the requested length when the buffer box is ticked
    quality_filter: bool = True        # flag shots that are too dark, blown out or blurred
    dup_filter: bool = True            # drop shots that look like an earlier shot
    dark_limit: float = 25.0           # mean luma below this (0-255) = too dark
    bright_limit: float = 235.0        # above = blown out
    sharp_limit: float = 3.0           # edge level below this = extreme blur only (tuned for mobile footage)
    plenty_ratio: float = 2.5          # PLENTY_RATIO: material at least this many times the length asked
    short_ratio: float = 1.2           # SHORT_RATIO: material no more than this many times the length asked
    edge_trim: float = 0.2             # Auto Shots drops this much from the start of every shot
    story_edge: float = 0.15           # Story Order starts every piece this much into its shot
    dup_hamming: int = 8               # fingerprints this close (of 64 bits) are the same picture
    max_probes: int = 200              # analysis work cap per story

    def sanitised(self) -> "CutConfig":
        """V3's clamps, so odd settings can never crash the planner."""
        mn = max(1, min(30, int(self.shot_min)))
        mx = max(mn, min(60, int(self.shot_max)))
        return CutConfig(**{**self.__dict__, "shot_min": mn, "shot_max": mx,
                            "buffer_seconds": max(0, min(300, int(self.buffer_seconds)))})


def parse_duration(text) -> int | None:
    """'50' / '50s' / '1:30' / '1:02:03' -> whole seconds (V3's reading). None if unreadable."""
    t = str(text).strip().lower().replace("sec", "").replace("s", "")
    if not t:
        return None
    try:
        if ":" in t:
            p = t.split(":")
            if len(p) == 2:
                return int(p[0]) * 60 + int(float(p[1]))
            return int(p[0]) * 3600 + int(p[1]) * 60 + int(float(p[2]))
        return int(float(t))
    except (ValueError, IndexError):
        return None


@dataclass
class Material:
    """One conformed clip as the planners see it."""
    source: str
    fps: Fraction
    total_frames: int
    scenes: list[tuple[int, int]]            # [start_frame, end_frame) covering the clip, from analyze()
    proxy: Path | None = None                # for the shot probe
    directory: Path | None = None            # where probe results are cached

    @property
    def seconds(self) -> float:
        return float(Fraction(self.total_frames) / self.fps)


def material_from(source_id: str, result, analysis: dict, fps: Fraction) -> Material:
    scenes = [(int(s["start_frame"]), int(s["end_frame"])) for s in analysis["scenes"]]
    return Material(source_id, fps, int(analysis["total_frames"]), scenes, result.proxy, result.directory)


@dataclass
class CutPlan:
    mode: str                                # V3's labels: SHOTS FULL LONG SPLIT ORDER BLOCK
    segments: list[Segment]
    stats: dict = field(default_factory=dict)
    shot_cuts: bool = False                  # One Block: touching pieces are deliberate cuts, keep them
    left_out: list = field(default_factory=list)   # shots that were not used, each with the reason (for the reviewer)
    decisions: list = field(default_factory=list)  # V6: every selected / rejected / shortened shot with its reason and scores
    warnings: list = field(default_factory=list)   # V6: Story Order quality warnings (they never change the plan)

    @property
    def frames(self) -> int:
        return sum(s.length for s in self.segments)


MODE_LABELS = {
    "ORDER": "story order - chronological, proportionally trimmed",
    "SPLIT": "shot-by-shot, full length, nothing trimmed",
    "SHOTS": "3-4s pieces, quality-checked shots",
    "LONG": "longer pieces (limited material, no repeats)",
    "FULL": "all material, even spread",
    "BLOCK": "single block",
    "STATEMENT": "picture opener, then the confirmed statement",
}


# --- shared helpers ------------------------------------------------------------

def _fr(mats: list[Material]) -> FrameRate:
    if not mats:
        raise PlanError("no clips to cut")
    if len({m.fps for m in mats}) != 1:
        raise PlanError("all clips must be at the same frame rate")
    if len({m.source for m in mats}) != len(mats):
        raise PlanError("each clip needs its own source id")
    return FrameRate(mats[0].fps)


def _sec(fr: FrameRate, frames: int) -> float:
    return float(fr.frames_to_seconds(frames))


def _shots(m: Material, fr: FrameRate, min_len: float) -> list[tuple[float, float]]:
    """V3 detect_shots + the callers' fallback: scenes at least `min_len` long; with none, the whole clip."""
    shots = [(_sec(fr, a), _sec(fr, b)) for a, b in m.scenes if _sec(fr, b) - _sec(fr, a) >= min_len]
    return shots or [(0.0, m.seconds)]


def _to_segments(fr: FrameRate, mats: list[Material], pieces) -> list[Segment]:
    """[(source, start_seconds, length_seconds)] -> whole-frame segments, kept inside each clip, touching ones joined."""
    total = {m.source: m.total_frames for m in mats}
    out: list[Segment] = []
    for src, start, length in pieces:
        n = fr.seconds_to_frames(Fraction(length).limit_denominator(100000), "round")
        a = fr.seconds_to_frames(Fraction(start).limit_denominator(100000), "round")
        if n < 1:
            continue
        a = max(0, min(a, total[src] - n))                 # V3 clamps the in-point inside the clip
        b = min(a + n, total[src])
        if b > a:
            out.append(Segment(src, a, b))
    return merge_touching(out)


def _keeps_seconds(fr: FrameRate, keeps) -> dict[str, list[tuple[float, float]]]:
    return {src: [(_sec(fr, a), _sec(fr, b)) for a, b in rs] for src, rs in (keeps or {}).items()}


def _subtract(s: float, e: float, ranges):
    pieces = [(s, e)]
    for a, b in ranges:
        nxt = []
        for ps, pe in pieces:
            if b <= ps or a >= pe:
                nxt.append((ps, pe))
            else:
                if ps < a:
                    nxt.append((ps, a))
                if b < pe:
                    nxt.append((b, pe))
        pieces = nxt
    return pieces


# --- ONE BLOCK -----------------------------------------------------------------

def plan_block_split(mats: list[Material]) -> CutPlan:
    """Cut at every detected shot change, keep EVERY shot at full length, opening and end included.
    V3: boundaries are the starts of shots of at least 1 s plus 0 and the end; pieces under 0.5 s are not made."""
    fr = _fr(mats)
    pieces = []
    for m in mats:
        shots = [(a, b) for a, b in m.scenes if _sec(fr, b) - _sec(fr, a) >= 1.0]
        bounds = sorted({a for a, _ in shots} | {0, m.total_frames})
        min_frames = fr.seconds_to_frames(Fraction(1, 2), "ceil")
        for a, b in zip(bounds, bounds[1:]):
            if b - a >= min_frames:
                pieces.append(Segment(m.source, a, b))
    return CutPlan("SPLIT", pieces, {"shots": len(pieces)}, shot_cuts=True)       # NOT merged: the cuts are the point


# --- STORY ORDER ---------------------------------------------------------------

def plan_story_order(mats: list[Material], edit_seconds: float, cfg: CutConfig | None = None,
                     keeps: dict | None = None) -> CutPlan:
    """Every shot, in order, trimmed in proportion to fill `edit_seconds`; never shuffled.
    Keep ranges: a shot lying wholly inside one is placed whole (V3); a range that only overlaps a shot does not protect it."""
    cfg = (cfg or CutConfig()).sanitised()
    fr = _fr(mats)
    shot_min = cfg.shot_min
    kp = _keeps_seconds(fr, keeps)

    all_shots = []
    for m in mats:
        for s, e in _shots(m, fr, shot_min):
            if e - s >= shot_min:
                all_shots.append((m.source, s, e))
    if not all_shots:
        return CutPlan("BLOCK", [], {"shots": 0})

    protected, free = [], []
    for src, s, e in all_shots:
        if any(s >= ks and e <= ke for ks, ke in kp.get(src, [])):
            protected.append((src, s, e - s))
        else:
            free.append((src, s, e))

    remaining = max(0.0, edit_seconds - sum(p[2] for p in protected))
    total_free = sum(e - s for _, s, e in free)

    segments = []
    if free and total_free > 0:
        scale = remaining / total_free
        leftover = remaining
        for i, (src, s, e) in enumerate(free):
            natural = e - s
            if i == len(free) - 1:
                take = max(shot_min, min(natural, int(leftover)))          # the last shot absorbs the rounding
            else:
                take = max(shot_min, min(natural, int(natural * scale)))
                take = min(take, int(leftover))
            if take >= shot_min and leftover > 0:
                segments.append((src, s + cfg.story_edge, take))
                leftover -= take
            if leftover <= 0:
                break

    ordered, seg_i, left_out = [], 0, []
    for src, s, e in all_shots:
        hit = next((p for p in protected if p[0] == src and abs(p[1] - s) < 0.5), None)
        if hit:
            ordered.append(hit)
        elif seg_i < len(segments):
            ordered.append(segments[seg_i])
            seg_i += 1
        else:
            left_out.append({"source": src, "from_s": round(s, 2), "to_s": round(e, 2), "why": "no room left in the length asked"})
    segs = _to_segments(fr, mats, ordered)
    plan = CutPlan("ORDER", segs, {"shots": len(ordered), "dup": 0, "bad": 0, "used_bad": False})
    plan.left_out = left_out
    return plan


# --- AUTO SHOTS ----------------------------------------------------------------

def _hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def annotate_shots(mats: list[Material], fr: FrameRate, cfg: CutConfig, probe=None):
    """V3 prepare_material + analyze_shots. -> (shots, n_dup, n_bad); a shot is a dict with clip/s/e/bad/dup.
    `probe(material, start_s, end_s) -> (signature, luma, sharpness)`; default = shotprobe.probe_shot."""
    raw = []
    for m in mats:
        for s, e in _shots(m, fr, cfg.shot_min):
            if e - s >= cfg.shot_min:
                raw.append((m, s, e))
    if not raw:
        return [], 0, 0
    need = cfg.dup_filter or cfg.quality_filter
    probes = {}
    if need:
        if probe is None:
            from .shotprobe import probe_shot as probe
        import concurrent.futures as fut
        idxs = list(range(min(len(raw), cfg.max_probes)))
        with fut.ThreadPoolExecutor(max_workers=6) as ex:
            probes = dict(zip(idxs, ex.map(lambda i: probe(raw[i][0], raw[i][1], raw[i][2]), idxs)))
    out, sigs, n_dup, n_bad = [], [], 0, 0
    for i, (m, s, e) in enumerate(raw):
        info = {"clip": m.source, "s": s, "e": e, "bad": False, "dup": False}
        if i in probes:
            sig, luma, sharp = probes[i]
            if cfg.dup_filter and sig is not None:
                if any(_hamming(sig, prev) <= cfg.dup_hamming for prev in sigs):
                    info["dup"] = True
                    n_dup += 1
                else:
                    sigs.append(sig)
            if cfg.quality_filter and not info["dup"]:
                if luma is not None and (luma < cfg.dark_limit or luma > cfg.bright_limit):
                    info["bad"] = True
                elif sharp is not None and sharp < cfg.sharp_limit:
                    info["bad"] = True
                if info["bad"]:
                    n_bad += 1
        out.append(info)
    return out, n_dup, n_bad


def plan_auto_shots(mats: list[Material], edit_seconds: float, cfg: CutConfig | None = None,
                    quality_action: str = "use", keeps: dict | None = None, probe=None,
                    seed: int | None = None) -> CutPlan:
    """Adaptive cut, never repeats a spot.
    keeps: {source: [(start_frame, end_frame)]} placed whole at the front, never trimmed, never repeated.
    quality_action: 'use' keeps flagged shots in; 'skip' leaves them out unless the good material would run short.
    Three cases by how much material there is: SHORT (about all of it), SCARCE (longer pieces, one per shot), PLENTY (3-4 s pieces)."""
    cfg = (cfg or CutConfig()).sanitised()
    fr = _fr(mats)
    rng = random.Random(seed)
    shot_min, shot_max = cfg.shot_min, cfg.shot_max
    annotated, n_dup, n_bad = annotate_shots(mats, fr, cfg, probe)
    if not annotated:
        return CutPlan("BLOCK", [], {})

    usable_all = [a for a in annotated if not a["dup"]]
    used_bad = False
    if quality_action == "skip":
        good = [a for a in usable_all if not a["bad"]]
        if sum(a["e"] - a["s"] - cfg.edge_trim for a in good) >= edit_seconds * cfg.short_ratio:
            pool = good
        else:
            pool, used_bad = usable_all, True              # not enough good material: flagged shots come back
    else:
        pool, used_bad = usable_all, n_bad > 0

    kp = _keeps_seconds(fr, keeps)
    protected = []
    for m in mats:
        for a, b in kp.get(m.source, []):
            protected.append((m.source, float(a), int(b - a)))
    edit_sec = max(0, edit_seconds - sum(p[2] for p in protected))        # auto fills the rest

    pool_ids = {id(a) for a in pool}
    left_out = [{"source": a["clip"], "from_s": round(a["s"], 2), "to_s": round(a["e"], 2),
                 "why": "looks like an earlier shot" if a["dup"] else
                        "flagged by the picture check (dark, blown out or blurred); there was enough good material without it"}
                for a in annotated if id(a) not in pool_ids]
    usable = []
    for a in pool:
        s0 = a["s"] + cfg.edge_trim
        for ps, pe in _subtract(s0, a["e"], kp.get(a["clip"], [])):
            if pe - ps >= shot_min:
                usable.append((a["clip"], ps, pe - ps))
    stats = {"dup": n_dup, "bad": n_bad, "used_bad": used_bad}

    def done(mode, pieces):
        stats["shots"] = len(pieces)
        plan = CutPlan(mode, _to_segments(fr, mats, protected + pieces), stats)
        plan.left_out = left_out
        return plan

    if not usable and not protected:
        return CutPlan("BLOCK", [], {"dup": n_dup, "bad": n_bad})
    if not usable:
        stats["used_bad"] = False
        return done("SHOTS", [])
    total = sum(u[2] for u in usable)
    stats["usable_seconds"] = round(total, 2)

    # SHORT: not much more material than asked for: use it all
    if total <= edit_sec * cfg.short_ratio:
        pieces, placed = [], 0
        for c, inpt, ln in usable:
            take = min(int(ln), max(0, edit_sec - placed))
            if take >= shot_min or (take > 0 and placed + take == edit_sec):
                pieces.append((c, inpt, int(take)))
                placed += int(take)
        return done("FULL", pieces)

    # SCARCE: longer pieces, one per shot
    if total < edit_sec * cfg.plenty_ratio:
        factor = edit_sec / total
        segs = []
        for c, inpt, ln in usable:
            want = max(shot_min, math.floor(ln * factor))
            segs.append([c, inpt, min(int(ln), want), int(ln)])
        placed, i = sum(s[2] for s in segs), 0
        while placed < edit_sec and i < 500:
            s = segs[i % len(segs)]
            if s[2] < s[3]:
                s[2] += 1
                placed += 1
            i += 1
        while placed > edit_sec:
            s = max(segs, key=lambda x: x[2])
            if s[2] <= shot_min:
                break
            s[2] -= 1
            placed -= 1
        rng.shuffle(segs)
        return done("LONG", [(s[0], s[1], s[2]) for s in segs])

    # PLENTY: 3-4 s pieces, shots interleaved
    shot_slots = []
    for c, inpt, ln in usable:
        slots, pos, end = [], inpt, inpt + ln
        while pos + shot_min <= end:
            seg = min(rng.randint(shot_min, shot_max), end - pos)
            slots.append((c, pos, int(seg)))
            pos += seg
        if slots:
            shot_slots.append(slots)
    rng.shuffle(shot_slots)
    pieces, remaining, level = [], edit_sec, 0
    while remaining >= shot_min:
        placed_any = False
        for slots in shot_slots:
            if remaining < shot_min:
                break
            if level < len(slots):
                c, inpt, seg = slots[level]
                seg = min(seg, remaining)
                if seg >= shot_min:
                    pieces.append((c, inpt, seg))
                    remaining -= seg
                    placed_any = True
        level += 1
        if not placed_any:
            break
    if remaining > 0 and pieces:
        c, inpt, seg = pieces[-1]
        pieces[-1] = (c, inpt, seg + remaining)             # the last piece takes what is left
    return done("SHOTS", pieces)


# --- the edit list ---------------------------------------------------------------

def plan_edl(title: str, mats: list[Material], results: dict, mode: str, edit_seconds: float | None = None,
             cfg: CutConfig | None = None, keeps: dict | None = None, quality_action: str = "use",
             probe=None, seed: int | None = None, strategy: str = "v54", motion_probe=None,
             review: bool = True, relevance=None, variety: bool = True, size_probe=None, memory=None,
             statement=None, accept_over: bool = False, story_rules=None, learned_ec: dict | None = None) -> tuple[EDL, CutPlan]:
    """Plan in `mode` ('auto', 'block', 'story_order') and return the edit list. `results` = {source_id: ConformResult}.
    `strategy` ('scored' or 'v54') only affects Auto Shots: 'v54' is V5.4's planner exactly (seeded shuffle); 'scored' is the V6
    deterministic scoring (the seed is ignored) and falls back to 'v54' if it fails, saying so in plan.stats['strategy_fallback'].
    The library default stays 'v54' so existing callers get exactly what they always got; the apps pass DEFAULT_STRATEGY.
    One Block never looks at `strategy`. Story Order is planned by V5.4's code in every case; `review` only adds the report."""
    if mode not in MODES:
        raise PlanError(f"mode must be one of {', '.join(MODES)}, not {mode!r}")
    if strategy not in STRATEGIES:
        raise PlanError(f"strategy must be one of {', '.join(STRATEGIES)}, not {strategy!r}")
    if mode != "block" and (edit_seconds is None or edit_seconds <= 0):
        raise PlanError("give the length to cut to (seconds)")
    if mode == "block":
        plan = plan_block_split(mats)
    elif mode == "story_order":
        plan = plan_story_order(mats, edit_seconds, cfg, keeps)
        if review and plan.segments:
            try:
                from .editorial import review_story_order
                review_story_order(plan, mats, cfg, keeps, probe, motion_probe)
            except Exception as e:                             # noqa: BLE001 - a report must never stop a plan
                plan.warnings = []
                plan.stats["review_failed"] = f"{type(e).__name__}: {e}"
    else:
        def _auto(es, kp):
            pl, fallback = None, ""
            if strategy == "scored":
                try:
                    from .editorial import config_with, plan_auto_shots_scored
                    pl = plan_auto_shots_scored(mats, es, cfg, quality_action, kp, probe, motion_probe,
                                                ec=config_with(learned_ec, bool(variety)), relevance=relevance, size_probe=size_probe, memory=memory)
                except Exception as e:                         # noqa: BLE001 - V5.4's planner is the fallback, and the note says so
                    pl = None
                    fallback = f"{type(e).__name__}: {e}"
            if pl is None:
                pl = plan_auto_shots(mats, es, cfg, quality_action, kp, probe, seed)
                pl.stats["strategy"] = "v54"
                if strategy == "scored":
                    pl.stats["strategy_fallback"] = fallback
            return pl
        plan = None
        if statement is not None:
            # A confirmed statement range: picture opener, then the statement (storycut.py). Picture-only lengths return None and
            # fall through to the normal planner, which is exactly what a short bulletin slot wants.
            from .storycut import plan_statement_cut

            def _picture(es, kp):
                merged = {k: list(v) for k, v in (keeps or {}).items()}
                for k, v in kp.items():
                    merged.setdefault(k, []).extend(v)
                return _auto(es, merged)
            plan = plan_statement_cut(mats, edit_seconds, statement, _picture, story_rules, accept_over)
        if plan is None:
            plan = _auto(edit_seconds, keeps)
            if statement is not None:
                plan.stats["statement_skipped"] = f"{edit_seconds:g} s is a picture-only length: no statement is used (for voiceover)"
    if not plan.segments:                                      # V3: nothing usable -> the first clip whole
        first = mats[0]
        plan = CutPlan("BLOCK", [Segment(first.source, 0, first.total_frames)], plan.stats)
    edl = EDL(title, mats[0].fps)
    for m in mats:
        edl.add_source(m.source, results[m.source])
    edl.segments = list(plan.segments)
    edl.shot_cuts = plan.shot_cuts
    edl.validate({m.source: m.total_frames for m in mats})
    return edl, plan


# --- loading clips (shared by the command line and the job queue) -------------------------------

def source_ids(files) -> dict[str, str]:
    """{file: source id}: the file name without extension, made safe and unique."""
    out, used = {}, set()
    for f in files:
        sid = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in Path(f).stem) or "clip"
        base, n = sid, 2
        while sid in used:
            sid, n = f"{base}_{n}", n + 1
        used.add(sid)
        out[str(f)] = sid
    return out


def load_materials(files, cache, cfg=None, progress=None):
    """Conform and analyse each clip. -> (results {id: ConformResult}, materials [Material], ids {file: id})."""
    from .analyze import analyze
    from .conform import conform
    from .config import ProjectConfig
    cfg = cfg or ProjectConfig()
    ids = source_ids(files)
    results, mats = {}, []
    for n, f in enumerate(files):
        sid = ids[str(f)]
        if progress:
            progress("analyse", n, len(files))
        results[sid] = conform(f, cache, cfg)
        mats.append(material_from(sid, results[sid], analyze(results[sid], cfg), cfg.fps))
    if progress:
        progress("analyse", len(files), len(files))
    return results, mats, ids


def keeps_from_items(items, ids: dict[str, str], fr: FrameRate) -> dict[str, list[tuple[int, int]]]:
    """['name=IN-OUT, IN-OUT', ...] -> {source id: [(in_frame, out_frame)]}. `name` is a clip's file name, with or without extension."""
    from .plan import parse_keep_ranges
    by_name = {}
    for f, sid in ids.items():
        by_name[Path(f).stem] = sid
        by_name[Path(f).name] = sid
        by_name[sid] = sid
    keeps: dict[str, list] = {}
    for item in items:
        name, _, text = str(item).partition("=")
        name = name.strip()
        if name not in by_name or not text.strip():
            raise PlanError(f"Protect parts: the line \u201c{str(item).strip()[:80]}\u201d is not in the form CLIP = IN-OUT, with CLIP one of: "
                            f"{', '.join(sorted(set(Path(f).stem for f in ids)))}. Fix the line or clear the Protect parts box.")
        keeps.setdefault(by_name[name], []).extend(parse_keep_ranges(text, fr))
    return keeps
