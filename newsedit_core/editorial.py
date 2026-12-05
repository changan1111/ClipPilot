"""V6 editorial layer: deterministic, explainable Auto Shots selection and quality warnings for Story Order.

What this module is
    plan_auto_shots_scored   Auto Shots, strategy "scored". Same inputs, same material pool rules, same output length rules as V5.4
                             (autocut.plan_auto_shots, still there as strategy "v54"), but the choice and order of pieces comes from a
                             measured score instead of a seeded shuffle. Same footage + same settings = same cut, always (the seed is ignored).
    review_story_order       Story Order. Reads a finished plan and reports what was kept, shortened or left out and raises warnings.
                             It never changes the plan: no reordering, no trimming, no dropping.

The score of a candidate piece (all factors 0..1, every one a measurement, none invented)
    quality     exposure (brightness against the dark/blown limits) and sharpness (edge level against the blur limit), averaged
    uniqueness  how different the picture is from the closest piece already chosen (fingerprint distance, 24 of 64 bits = fully different)
    continuity  against the previous piece: same clip (a stand-in for same location) and small brightness jump (no abrupt jump)
    duration    how well the piece length fits the length this footage deserves (still footage short, moving footage longer, inside
                the user's shot minimum / maximum) and the time left
    relevance   NOT ASSESSED. V6 has no reliable story text or metadata to measure it against, so its weight is zero and no
                reason ever mentions it. (A shot is never called relevant because of its filename.)
    total = 0.35 quality + 0.30 uniqueness + 0.15 continuity + 0.20 duration - 0.25 for every piece already chosen from the same shot
No factor can alone decide the cut: the largest weight is 0.35, and a poor-picture shot is only ever pushed to the back of the queue,
it is never banned (unless the editor chose quality "skip", and then V5.4's rule applies: flagged shots come back when the good
material would run short). Protected ranges go in first, whole, exactly as in V5.4.

V6.3 adds shot-size variety: where a face is visible (shotsize.py) the shot is a close-up, medium or wide, and choosing the same size again
and again costs a small penalty (0.12 for each of the pieces just before it that have the same size). Shots with no visible face have no size
and are never penalised or rewarded. It is off when scikit-image is missing or the editor switches it off.

No model, no network, no new dependency beyond what V5.4 already uses (ffmpeg probes; the optional shot-size face detector needs scikit-image). Everything is optional: the caller falls back to
V5.4's planner if anything here fails, and with strategy "v54" none of this code runs.
"""
from __future__ import annotations

import concurrent.futures as fut
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from .autocut import CutConfig, CutPlan, Material, PlanError, _fr, _hamming, _keeps_seconds, _sec, _shots, _subtract, _to_segments

BITS = 64


@dataclass(frozen=True)
class EditorialConfig:
    # weights (sum to 1.0; relevance is not assessed so it has none)
    w_quality: float = 0.35
    w_unique: float = 0.30
    w_continuity: float = 0.15
    w_duration: float = 0.20
    repeat_penalty: float = 0.25        # subtracted for every piece already taken from the same shot
    # relevance: only when the editor gives story text AND some shots have text evidence (a clip note, or transcript text from a provider).
    # The four base weights are then scaled by (1 - w_relevance) and relevance takes w_relevance. Shots with no evidence stay neutral (0.5).
    w_relevance: float = 0.20
    relevance_active: bool = False       # set by the planner, not by the user
    # quality curve
    comfortable_low: float = 55.0       # brightness (0-255) from here to comfortable_high scores 1.0 for exposure
    comfortable_high: float = 200.0
    good_sharp_factor: float = 4.0      # sharpness this many times the blur limit scores 1.0
    # diversity / continuity
    unique_full_bits: int = 24          # a fingerprint this far (of 64 bits) from every chosen piece is fully unique
    abrupt_luma_jump: float = 70.0      # a brightness jump this big between neighbours is "abrupt"
    # shot size (V6.3, see shotsize.py): not repeating the same known size
    use_size: bool = True
    # edit memory (V6.3): parts of a clip that editors marked wrong or right before
    memory_penalty: float = 0.30        # subtracted for a shot an editor marked wrong (pushed to the back, never banned)
    memory_bonus: float = 0.05          # added for a shot an editor marked right
    memory_overlap: float = 0.5         # a verdict counts for a shot when it covers this share of the shorter of the two
    size_repeat_penalty: float = 0.12   # subtracted for each of the (up to 3) pieces straight before this one that have the same size
    static_penalty: float = 0.0         # V7.3: subtracted for a still picture (motion below static_ydif); 0 = off. Only learning from editors' replacements sets it (replace.py)
    # motion (YDIF, see shotmotion.py)
    use_motion: bool = True
    static_ydif: float = 0.8            # below: the picture is effectively still
    moving_ydif: float = 4.0            # above: clear movement
    # duplicate clusters: a later duplicate replaces the earlier one only if it is this much better in quality
    dup_better_margin: float = 0.15
    # Story Order warnings
    long_static_seconds: float = 8.0    # also the longest a still shot is allowed to run in Auto Shots' longer-piece case
    low_quality_flag: bool = True

    def weights_sum(self) -> float:
        return self.w_quality + self.w_unique + self.w_continuity + self.w_duration


LEARNED_BOUNDS = {"size_repeat_penalty": (0.12, 0.24), "static_penalty": (0.0, 0.15)}     # what learning from editors may set, and no further


def config_with(learned: dict | None, use_size: bool = True) -> "EditorialConfig":
    """EditorialConfig with the numbers learned from editors' replacements (replace.learned_editorial). Unknown keys are ignored and every
    number is forced inside LEARNED_BOUNDS, so whatever is in the learning folder can never move a cut far."""
    kw = {}
    for k, (lo, hi) in LEARNED_BOUNDS.items():
        v = (learned or {}).get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
            kw[k] = max(lo, min(hi, float(v)))
    return EditorialConfig(use_size=use_size, **kw)


# --- measurements ------------------------------------------------------------------------------

@dataclass
class Shot:
    idx: int
    clip: str
    s: float
    e: float
    sig: int | None = None
    luma: float | None = None
    sharp: float | None = None
    motion: float | None = None
    mem: int = 0                        # +1 marked right before, -1 marked wrong before, 0 nothing known
    size: str | None = None             # "close" / "medium" / "wide" when a face was found, else None (not measured)
    face_ratio: float | None = None
    q: float = 0.5
    q_known: bool = False
    bad: bool = False
    bad_why: str = ""
    dup_of: int | None = None
    dup_bits: int | None = None
    rel: float | None = None
    rel_terms: list = field(default_factory=list)
    rel_from: str = ""

    @property
    def dur(self) -> float:
        return self.e - self.s


def exposure_score(luma, cfg: CutConfig, ec: EditorialConfig):
    if luma is None:
        return None
    if luma < cfg.dark_limit or luma > cfg.bright_limit:
        return 0.0
    if luma < ec.comfortable_low:
        return (luma - cfg.dark_limit) / max(1e-9, ec.comfortable_low - cfg.dark_limit)
    if luma > ec.comfortable_high:
        return (cfg.bright_limit - luma) / max(1e-9, cfg.bright_limit - ec.comfortable_high)
    return 1.0


def sharpness_score(sharp, cfg: CutConfig, ec: EditorialConfig):
    if sharp is None:
        return None
    return max(0.0, min(1.0, sharp / max(1e-9, cfg.sharp_limit * ec.good_sharp_factor)))


def quality_of(luma, sharp, cfg: CutConfig, ec: EditorialConfig):
    """-> (score 0..1, known). Mean of the measurements that exist; 0.5 (neutral) and known=False when nothing was measured."""
    parts = [p for p in (exposure_score(luma, cfg, ec), sharpness_score(sharp, cfg, ec)) if p is not None]
    return (sum(parts) / len(parts), True) if parts else (0.5, False)


def flag_why(luma, sharp, cfg: CutConfig) -> str:
    """V5.4's own flag, word for word: too dark / blown out / blurred, '' when fine."""
    if luma is not None and luma < cfg.dark_limit:
        return f"too dark (brightness {luma:.0f})"
    if luma is not None and luma > cfg.bright_limit:
        return f"blown out (brightness {luma:.0f})"
    if sharp is not None and sharp < cfg.sharp_limit:
        return f"blurred (sharpness {sharp:.1f})"
    return ""


def measure_shots(mats: list[Material], fr, cfg: CutConfig, ec: EditorialConfig, probe=None, motion_probe=None, size_probe=None):
    """-> (shots, too_short, {shot idx: material}). Shots are exactly V5.4's candidates (autocut._shots, at least shot_min long)."""
    raw, too_short = [], []
    for m in mats:
        mine = [(a, b) for a, b in _shots(m, fr, cfg.shot_min) if b - a >= cfg.shot_min]
        whole_clip_fallback = len(mine) == 1 and mine[0] == (0.0, m.seconds) and len(m.scenes) > 1
        for a, b in mine:
            raw.append((m, a, b))
        if not whole_clip_fallback:
            for fa, fb in m.scenes:
                a, b = _sec(fr, fa), _sec(fr, fb)
                if b - a < cfg.shot_min:
                    too_short.append((m.source, a, b))
        if not mine and not m.scenes:
            too_short.append((m.source, 0.0, m.seconds))
    shots = [Shot(i, m.source, a, b) for i, (m, a, b) in enumerate(raw)]
    if not shots:
        return shots, too_short, {}
    idxs = list(range(min(len(raw), cfg.max_probes)))
    if cfg.dup_filter or cfg.quality_filter:
        if probe is None:
            from .shotprobe import probe_shot as probe
        with fut.ThreadPoolExecutor(max_workers=6) as ex:
            for i, (sig, luma, sharp) in zip(idxs, ex.map(lambda i: probe(raw[i][0], raw[i][1], raw[i][2]), idxs)):
                shots[i].sig, shots[i].luma, shots[i].sharp = sig, luma, sharp
    if ec.use_motion:
        if motion_probe is None:
            from .shotmotion import probe_motion as motion_probe
        def mot(i):
            try:
                return motion_probe(raw[i][0], raw[i][1], raw[i][2])
            except Exception:                                  # noqa: BLE001 - not measured
                return None
        with fut.ThreadPoolExecutor(max_workers=6) as ex:
            for i, mv in zip(idxs, ex.map(mot, idxs)):
                shots[i].motion = mv
    if ec.use_size:
        if size_probe is None:
            from . import shotsize
            size_probe = shotsize.probe_size if shotsize.available() else None
        if size_probe is not None:
            def siz(i):
                try:
                    return size_probe(raw[i][0], raw[i][1], raw[i][2])
                except Exception:                              # noqa: BLE001 - not measured
                    return (None, None)
            with fut.ThreadPoolExecutor(max_workers=4) as ex:
                for i, (cls, ratio) in zip(idxs, ex.map(siz, idxs)):
                    shots[i].size, shots[i].face_ratio = cls, ratio
    for sh in shots:
        if cfg.quality_filter:
            sh.q, sh.q_known = quality_of(sh.luma, sh.sharp, cfg, ec)
            sh.bad_why = flag_why(sh.luma, sh.sharp, cfg)
            sh.bad = bool(sh.bad_why)
    shots_materials = {i: raw[i][0] for i in range(len(raw))}
    return shots, too_short, shots_materials


def cluster_duplicates(shots: list[Shot], cfg: CutConfig, ec: EditorialConfig) -> None:
    """V5.4 keeps the first of a group of look-alikes. Here the better-looking one is kept when it is clearly better
    (margin in quality); otherwise the first, exactly as V5.4. Marks the others with dup_of / dup_bits."""
    if not cfg.dup_filter:
        return
    reps: list[Shot] = []
    for sh in shots:
        if sh.sig is None:
            continue
        match = next((r for r in reps if _hamming(sh.sig, r.sig) <= cfg.dup_hamming), None)
        if match is None:
            reps.append(sh)
            continue
        bits = _hamming(sh.sig, match.sig)
        if sh.q > match.q + ec.dup_better_margin:
            for x in shots:
                if x.dup_of == match.idx:
                    x.dup_of, x.dup_bits = sh.idx, _hamming(x.sig, sh.sig)
            match.dup_of, match.dup_bits = sh.idx, bits
            reps[reps.index(match)] = sh
        else:
            sh.dup_of, sh.dup_bits = match.idx, bits


# --- relevance (optional): story text against text evidence the editor supplied ---------------------------------

STOPWORDS = frozenset("""a about above after again all also am an and any are as at be because been before being below between both but by can did do does
doing down during each few for from further had has have having he her here hers him his how i if in into is it its just me more most my no nor not
now of off on once only or other our out over own same she should so some such than that the their theirs them then there these they this those through
to too under until up very was we were what when where which while who whom why will with would you your""".split())


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def tokens(text: str) -> set[str]:
    """Distinct meaningful words of a text: lower case, letters/digits of any language, no stop words, at least 3 characters, plural -s folded."""
    return {_stem(w) for w in re.findall(r"\w+", (text or "").casefold()) if len(w) >= 3 and w not in STOPWORDS and not w.isdigit()}


@dataclass
class Relevance:
    """What the editor knows about the story. `story` = the story's subject in words (a script paragraph, a headline, key names and places).
    `notes` = {source id: text}: what the editor says is in that clip. `evidence(material, start_s, end_s) -> text` is an optional provider
    of per-shot text (for example a transcript of what is said in the shot). File names are never used as evidence."""
    story: str = ""
    notes: dict = field(default_factory=dict)
    evidence: object = None

    def terms(self) -> set[str]:
        return tokens(self.story)


def notes_from_items(items, ids: dict[str, str]) -> dict[str, str]:
    """['name=what is in the clip', ...] -> {source id: text}. `name` is a clip's file name, with or without extension (like protect lines)."""
    by_name = {}
    for f, sid in ids.items():
        by_name[Path(f).stem] = sid
        by_name[Path(f).name] = sid
        by_name[sid] = sid
    notes: dict[str, str] = {}
    for item in items or []:
        name, _, text = str(item).partition("=")
        name = name.strip()
        if name not in by_name or not text.strip():
            raise PlanError(f"clip notes look like CLIP=what is in it, with CLIP one of: {', '.join(sorted(set(Path(f).stem for f in ids)))}")
        sid = by_name[name]
        notes[sid] = (notes.get(sid, "") + " " + text.strip()).strip()
    return notes


def assess_relevance(shots: list, raw_materials: dict, rel: Relevance | None) -> tuple[bool, str]:
    """Sets sh.rel (0..1 or None = no evidence), sh.rel_terms and sh.rel_from. -> (active, one-line statement of what was assessed)."""
    if rel is None or not (rel.story or "").strip():
        return False, "not assessed: no story text was given"
    terms = rel.terms()
    if not terms:
        return False, "not assessed: the story text has no usable words"
    need = min(len(terms), 3)
    known = 0
    for sh in shots:
        texts = []
        note = (rel.notes or {}).get(sh.clip)
        if note:
            texts.append(("clip note", note))
        if rel.evidence is not None:
            try:
                ev = rel.evidence(raw_materials[sh.idx], sh.s, sh.e)
            except Exception:                                   # noqa: BLE001 - no evidence is an answer, not an error
                ev = ""
            if ev:
                texts.append(("speech in the shot", ev))
        if not texts:
            continue
        known += 1
        hit, where = set(), []
        for label, text in texts:
            m = terms & tokens(text)
            if m:
                hit |= m
                where.append(label)
        sh.rel = min(1.0, len(hit) / need)
        sh.rel_terms = sorted(hit)
        sh.rel_from = " and ".join(where or [label for label, _ in texts])           # where it looked, matched or not
    if not known:
        return False, "not assessed: no clip note or transcript text was available for any shot (file names are not used)"
    return True, f"assessed from {known} of {len(shots)} shots with text evidence; the others are neutral"


# --- the factors ----------------------------------------------------------------------------------

def target_len(sh: Shot, cfg: CutConfig, ec: EditorialConfig) -> int:
    """The piece length this footage deserves, inside the editor's shot minimum and maximum: still shots stay short, moving shots
    get the longer length. Motion not measured: the lower middle of the range."""
    lo, hi = cfg.shot_min, cfg.shot_max
    if sh.motion is None or hi <= lo:
        return lo + (hi - lo) // 2
    t = (sh.motion - ec.static_ydif) / max(1e-9, ec.moving_ydif - ec.static_ydif)
    return lo + int(round(max(0.0, min(1.0, t)) * (hi - lo)))


def continuity(prev: Shot | None, cur: Shot, ec: EditorialConfig):
    """-> (score, notes). Same clip stands in for same location; a big brightness jump is an abrupt change."""
    if prev is None:
        return 1.0, []
    same = prev.clip == cur.clip
    loc = 0.8 if same else 0.5
    notes = ["same clip"] if same else []
    if prev.luma is not None and cur.luma is not None:
        jump = abs(prev.luma - cur.luma)
        lum = 1.0 - min(1.0, jump / ec.abrupt_luma_jump)
        if jump < 15:
            notes.append("similar brightness")
        return 0.5 * loc + 0.5 * lum, notes
    return loc, notes


def size_run(previous_sizes, size) -> int:
    """How many of the pieces straight before this one (at most 3) have the same KNOWN size. Unknown sizes are never counted."""
    if size is None:
        return 0
    n = 0
    for s in reversed(list(previous_sizes)[-3:]):
        if s == size:
            n += 1
        else:
            break
    return n


def uniqueness(min_bits: int | None, anything_chosen: bool, ec: EditorialConfig) -> float:
    if not anything_chosen:
        return 1.0
    if min_bits is None:
        return 0.5                                           # fingerprint missing: neither rewarded nor punished
    return min(1.0, min_bits / ec.unique_full_bits)


def duration_fit(length: int, target: int, remaining: float) -> float:
    fit = min(1.0, length / max(1, target))
    if length > remaining:
        fit *= max(0.0, remaining) / length
    return fit


def apply_memory(shots: list, memory, ec: EditorialConfig) -> None:
    """Sets sh.mem from verdicts [{"source", "start", "end", "verdict"}], newest first: the newest verdict that overlaps a shot decides.
    Only parts of the same clip that overlap by `memory_overlap` count; nothing is learned across different footage."""
    for sh in shots:
        for r in memory or []:
            if r["source"] != sh.clip:
                continue
            ov = min(sh.e, r["end"]) - max(sh.s, r["start"])
            if ov > 0 and ov >= ec.memory_overlap * min(sh.e - sh.s, r["end"] - r["start"]):
                sh.mem = 1 if r["verdict"] == "accept" else -1
                break


def total_score(ec: EditorialConfig, q, u, c, d, repeats: int, rel=None, same_size: int = 0, mem: int = 0, still: bool = False) -> float:
    base = ec.w_quality * q + ec.w_unique * u + ec.w_continuity * c + ec.w_duration * d
    if ec.relevance_active:
        base = (1.0 - ec.w_relevance) * base + ec.w_relevance * (0.5 if rel is None else rel)      # no evidence = neutral, never a penalty
    return (base - ec.repeat_penalty * repeats - ec.size_repeat_penalty * same_size - (ec.static_penalty if still else 0.0)
            - (ec.memory_penalty if mem < 0 else 0.0) + (ec.memory_bonus if mem > 0 else 0.0))


@dataclass
class Piece:
    shot: Shot
    start: float
    length: int
    target: int
    why_needed: str = ""
    trimmed_note: str = ""
    extended: bool = False
    # filled by _score_in_order
    scores: dict = field(default_factory=dict)
    nearest_bits: int | None = None
    bits_prev: int | None = None
    cont_notes: list = field(default_factory=list)
    repeats: int = 0
    same_size: int = 0
    size_change: tuple | None = None


def _score_in_order(pieces: list[Piece], ec: EditorialConfig) -> None:
    """Scores every piece against the ones before it in the final order: the numbers in the log are the ones that describe the cut."""
    for i, p in enumerate(pieces):
        sh = p.shot
        earlier = pieces[:i]
        bits = [_hamming(sh.sig, e.shot.sig) for e in earlier if sh.sig is not None and e.shot.sig is not None]
        p.nearest_bits = min(bits) if bits else None
        prev = pieces[i - 1].shot if i else None
        p.bits_prev = (_hamming(sh.sig, prev.sig) if prev is not None and sh.sig is not None and prev.sig is not None else None)
        u = uniqueness(p.nearest_bits, bool(earlier), ec)
        c, p.cont_notes = continuity(prev, sh, ec)
        d = duration_fit(p.length, p.target, float("inf"))
        p.repeats = sum(1 for e in earlier if e.shot.idx == sh.idx)
        p.same_size = size_run([e.shot.size for e in earlier], sh.size) if ec.use_size else 0
        p.size_change = ((prev.size, sh.size) if ec.use_size and prev is not None and prev.size and sh.size and prev.size != sh.size else None)
        still = sh.motion is not None and sh.motion < ec.static_ydif
        total = total_score(ec, sh.q, u, c, d, p.repeats, sh.rel, p.same_size, sh.mem, still)
        p.scores = {"quality": round(sh.q, 3), "uniqueness": round(u, 3), "continuity": round(c, 3), "duration": round(d, 3),
                    "relevance": (round(sh.rel, 3) if sh.rel is not None else None), "repetition_penalty": round(ec.repeat_penalty * p.repeats, 3), "total": round(total, 3)}
        if sh.mem:
            p.scores["edit_memory"] = round(ec.memory_bonus if sh.mem > 0 else -ec.memory_penalty, 3)
        if ec.use_size and sh.size is not None:
            p.scores["shot_size_penalty"] = round(ec.size_repeat_penalty * p.same_size, 3)
        if still and ec.static_penalty:
            p.scores["still_picture_penalty"] = round(-ec.static_penalty, 3)


LABELS_SIZE = {"close": "close-up", "medium": "medium shot", "wide": "wide shot"}


def _explain(p: Piece, ec: EditorialConfig, cfg: CutConfig) -> list[str]:
    sh, sc, out = p.shot, p.scores, []
    if p.why_needed:
        out.append(f"Selected – needed to maintain duration: {p.why_needed}" + (f" (picture flagged {sh.bad_why})" if sh.bad else ""))
    if ec.relevance_active and sh.rel is not None and sh.rel >= 0.5 and sh.rel_terms:
        out.append(f"Selected – supports the story (its {sh.rel_from} mentions: {', '.join(sh.rel_terms)})")
    if sh.q_known and sh.q >= 0.70 and not sh.bad:
        det = ", ".join(x for x in (f"brightness {sh.luma:.0f}" if sh.luma is not None else "", f"sharpness {sh.sharp:.1f}" if sh.sharp is not None else "") if x)
        out.append(f"Selected – high picture quality (quality {sh.q:.2f}: {det})")
    if p.nearest_bits is not None and sc["uniqueness"] >= 0.75:
        out.append(f"Selected – unique footage (the closest earlier piece differs by {p.nearest_bits} of {BITS} fingerprint bits)")
    elif p.bits_prev is not None and p.bits_prev >= 20:
        out.append(f"Selected – visually different from the previous piece ({p.bits_prev} of {BITS} fingerprint bits)")
    if p.bits_prev is not None and sc["continuity"] >= 0.75 and p.cont_notes:
        out.append(f"Selected – continues from the previous piece ({', '.join(p.cont_notes)})")
    if sh.mem > 0:
        out.append("Selected – an editor marked this part of the footage right in an earlier plan")
    elif sh.mem < 0:
        out.append("Selected anyway – an editor marked this part of the footage wrong in an earlier plan, but it was needed to fill the length")
    if p.size_change:
        a, b = p.size_change
        out.append(f"Selected – changes the shot size ({LABELS_SIZE[b]} after a {LABELS_SIZE[a]})")
    if sh.motion is not None:
        if sh.motion < ec.static_ydif and p.length <= cfg.shot_min:
            out.append(f"Selected – still footage kept short ({p.length} s)")
        elif sh.motion >= ec.moving_ydif and p.length == cfg.shot_max > cfg.shot_min:
            out.append(f"Selected – moving footage given the longer length ({p.length} s)")
    if not p.why_needed and (p.repeats > 0 or sh.bad or (p.nearest_bits is not None and sc["uniqueness"] < 0.3)):
        bits = []
        if p.repeats > 0:
            bits.append("a second piece from a shot already used")
        if sh.bad:
            bits.append(f"picture flagged {sh.bad_why}")
        if p.nearest_bits is not None and sc["uniqueness"] < 0.3:
            bits.append(f"similar to earlier footage, {p.nearest_bits} of {BITS} bits apart")
        out.append("Selected – needed to maintain duration: no better unused footage was left (" + "; ".join(bits) + ")")
    if not out:
        out.append(f"Selected – best remaining combined score ({sc['total']:.2f})")
    return out


def _decision(p: Piece, ec: EditorialConfig, cfg: CutConfig, case: str, prog_s: float | None = None) -> dict:
    sh = p.shot
    meas = {}
    if sh.luma is not None:
        meas["brightness"] = round(sh.luma, 1)
    if sh.sharp is not None:
        meas["sharpness"] = round(sh.sharp, 1)
    if sh.motion is not None:
        meas["motion"] = round(sh.motion, 2)
    if sh.size is not None:
        meas["shot_size"] = sh.size
        meas["face_height_percent"] = round(100 * (sh.face_ratio or 0), 1)
    if p.nearest_bits is not None:
        meas["nearest_earlier_bits"] = p.nearest_bits
    d = {"decision": "selected", "source": sh.clip, "from_s": round(p.start, 2), "to_s": round(p.start + p.length, 2),
         "seconds": p.length, "shot_from_s": round(sh.s, 2), "shot_to_s": round(sh.e, 2), "case": case,
         "scores": p.scores, "measurements": meas, "reasons": _explain(p, ec, cfg)}
    if p.trimmed_note:
        d["note"] = p.trimmed_note
    if sh.bad:
        d["flagged"] = sh.bad_why
    return d


# --- Auto Shots, scored -------------------------------------------------------------------------------

def plan_auto_shots_scored(mats: list[Material], edit_seconds: float, cfg: CutConfig | None = None, quality_action: str = "use",
                           keeps: dict | None = None, probe=None, motion_probe=None, ec: EditorialConfig | None = None,
                           relevance: Relevance | None = None, size_probe=None, memory=None) -> CutPlan:
    cfg = (cfg or CutConfig()).sanitised()
    ec = ec or EditorialConfig()
    fr = _fr(mats)
    shot_min, shot_max = cfg.shot_min, cfg.shot_max
    shots, too_short, raw_mats = measure_shots(mats, fr, cfg, ec, probe, motion_probe, size_probe)
    if not shots:
        return CutPlan("BLOCK", [], {"strategy": "scored"})
    apply_memory(shots, memory, ec)
    rel_active, rel_note = assess_relevance(shots, raw_mats, relevance)
    ec = replace(ec, relevance_active=rel_active)
    cluster_duplicates(shots, cfg, ec)
    n_dup = sum(1 for s in shots if s.dup_of is not None)
    n_bad = sum(1 for s in shots if s.bad and s.dup_of is None)             # V5.4 counts flags on non-duplicates only
    by_idx = {s.idx: s for s in shots}

    usable_all = [s for s in shots if s.dup_of is None]
    used_bad = False
    if quality_action == "skip":
        good = [s for s in usable_all if not s.bad]
        if sum(s.dur - cfg.edge_trim for s in good) >= edit_seconds * cfg.short_ratio:
            pool = good
        else:
            pool, used_bad = usable_all, True
    else:
        pool, used_bad = usable_all, n_bad > 0

    kp = _keeps_seconds(fr, keeps)
    protected = []
    for m in mats:
        for a, b in kp.get(m.source, []):
            protected.append((m.source, float(a), int(b - a)))
    edit_sec = int(max(0, edit_seconds - sum(p[2] for p in protected)))

    rejected: list[dict] = []

    def reject(sh, code, why):
        rejected.append({"decision": "rejected", "code": code, "source": sh.clip, "from_s": round(sh.s, 2), "to_s": round(sh.e, 2), "why": why})

    for src, a, b in too_short:
        rejected.append({"decision": "rejected", "code": "duration", "source": src, "from_s": round(a, 2), "to_s": round(b, 2),
                         "why": f"Rejected – unsuitable duration ({b - a:.1f} s is under the {shot_min} s minimum shot length)"})
    for sh in shots:
        if sh.dup_of is not None:
            o = by_idx[sh.dup_of]
            reject(sh, "duplicate", f"Rejected – duplicate footage (looks like {o.clip} {o.s:.1f}-{o.e:.1f} s, {sh.dup_bits} of {BITS} fingerprint bits apart)")
    pool_ids = {s.idx for s in pool}
    for sh in usable_all:
        if sh.idx not in pool_ids:
            reject(sh, "quality", f"Rejected – poor picture quality ({sh.bad_why}); there was enough good footage without it")

    usable: list[tuple[Shot, float, float]] = []
    for sh in pool:
        for ps, pe in _subtract(sh.s + cfg.edge_trim, sh.e, kp.get(sh.clip, [])):
            if pe - ps >= shot_min:
                usable.append((sh, ps, pe - ps))
    usable_ids = {u[0].idx for u in usable}
    for sh in pool:
        if sh.idx not in usable_ids:
            reject(sh, "protected", "Rejected – already covered by a protected range (kept whole at the front)")
    stats = {"strategy": "scored", "dup": n_dup, "bad": n_bad, "used_bad": used_bad,
             "motion_measured": sum(1 for s in shots if s.motion is not None), "seed_ignored": True, "relevance": rel_note,
             "size_measured": sum(1 for s in shots if s.size is not None),
             "memory_wrong": sum(1 for s in shots if s.mem < 0), "memory_right": sum(1 for s in shots if s.mem > 0),
             "memory_used": sum(1 for s in shots if s.mem)}

    prot_decisions = [{"decision": "selected", "source": src, "from_s": round(a, 2), "to_s": round(a + n, 2), "seconds": n, "case": "protected",
                       "scores": None, "measurements": {}, "reasons": ["Selected – protected: you asked to keep this part whole"]}
                      for src, a, n in protected]

    def finish(mode, case, pieces: list[Piece], extra_reject=()):
        _score_in_order(pieces, ec)
        stats["shots"] = len(pieces)
        stats["case"] = case
        plan = CutPlan(mode, _to_segments(fr, mats, protected + [(p.shot.clip, p.start, p.length) for p in pieces]), stats)
        rej = rejected + list(extra_reject)
        plan.left_out = [{"source": r["source"], "from_s": r["from_s"], "to_s": r["to_s"], "why": r["why"]} for r in rej]
        plan.decisions = prot_decisions + [_decision(p, ec, cfg, case) for p in pieces] + rej
        return plan

    if not usable and not protected:
        return CutPlan("BLOCK", [], {"strategy": "scored", "dup": n_dup, "bad": n_bad})
    if not usable:
        stats["used_bad"] = False
        return finish("SHOTS", "protected only", [])
    total = sum(u[2] for u in usable)
    stats["usable_seconds"] = round(total, 2)
    order_key = {}                                                           # chronological base order: input clip order, then time
    for sh, ps, ln in usable:
        order_key[(sh.idx, ps)] = len(order_key)

    # ---- SHORT: about all of it is needed -------------------------------------------------------
    if total <= edit_sec * cfg.short_ratio:
        pieces = [Piece(sh, ps, int(ln), target_len(sh, cfg, ec), why_needed="little footage, all usable footage is used") for sh, ps, ln in usable]
        excess = sum(p.length for p in pieces) - edit_sec
        extra = []
        def keep_value(sh):                                                                  # relevance, when assessed, protects footage from being trimmed
            base = 0.5 * sh.q + 0.5 * (0.5 if sh.rel is None else sh.rel) if ec.relevance_active else sh.q
            return base + (0.3 * sh.mem if sh.mem else 0.0)
        by_value = sorted(range(len(pieces)), key=lambda i: (keep_value(pieces[i].shot), -i))   # least valuable first, later footage first
        dropped = set()
        for i in by_value:
            if excess <= 0:
                break
            p = pieces[i]
            room = p.length - shot_min
            if room > 0:
                cut = min(excess, room)
                p.length -= cut
                p.trimmed_note = f"shortened by {cut} s to meet the duration (lowest picture quality shortened first)"
                excess -= cut
        for i in by_value:
            if excess <= 0:
                break
            p = pieces[i]
            if i in dropped:
                continue
            if excess >= p.length:
                excess -= p.length
                dropped.add(i)
                extra.append({"decision": "rejected", "code": "not_needed", "source": p.shot.clip, "from_s": round(p.start, 2),
                              "to_s": round(p.start + p.length, 2),
                              "why": f"Rejected – not needed: the requested duration was already filled (lowest-quality footage dropped, quality {p.shot.q:.2f})"})
            else:
                p.length -= excess
                p.trimmed_note = f"shortened by {excess} s to meet the duration exactly"
                excess = 0
        pieces = [p for i, p in enumerate(pieces) if i not in dropped]
        return finish("FULL", "SHORT", pieces, extra)

    # ---- SCARCE: one longer piece from every usable shot ----------------------------------------------
    if total < edit_sec * cfg.plenty_ratio and len(usable) * shot_min <= edit_sec:      # V5.4 runs over here (every shot keeps its minimum); scored chooses instead
        factor = edit_sec / total
        rows = []
        for sh, ps, ln in usable:
            want = max(shot_min, int(ln * factor // 1))
            rows.append([sh, ps, min(int(ln), want), int(ln)])
        placed, i = sum(r[2] for r in rows), 0
        while placed < edit_sec and i < 500:
            r = rows[i % len(rows)]
            if r[2] < r[3]:
                r[2] += 1
                placed += 1
            i += 1
        while placed > edit_sec:
            r = max(rows, key=lambda x: x[2])
            if r[2] <= shot_min:
                break
            r[2] -= 1
            placed -= 1
        # still shots are not allowed to linger: the surplus goes to moving / unmeasured shots that have room
        surplus = 0
        capped = set()
        for k, r in enumerate(rows):
            if r[0].motion is not None and r[0].motion < ec.static_ydif and r[2] > ec.long_static_seconds:
                cut = r[2] - int(ec.long_static_seconds)
                r[2] -= cut
                surplus += cut
                capped.add(k)
        for allow_capped in (False, True):                                    # first to other shots, then (if nowhere else) back: the length asked is kept
            progressed = True
            while surplus > 0 and progressed:
                progressed = False
                for k, r in enumerate(rows):
                    if surplus <= 0:
                        break
                    if (allow_capped or k not in capped) and r[2] < r[3]:
                        r[2] += 1
                        surplus -= 1
                        progressed = True
        pieces = []
        for k, (sh, ps, n, ln) in enumerate(rows):
            p = Piece(sh, ps, n, max(n, target_len(sh, cfg, ec)), why_needed="limited footage, every usable shot is used at a longer length")
            if k in capped:
                p.trimmed_note = f"still footage limited to {int(ec.long_static_seconds)} s; the time went to other shots"
            pieces.append(p)
        return finish("LONG", "SCARCE", _sequence(pieces, ec))

    # ---- PLENTY: choose by score ---------------------------------------------------------------------
    slots: list[Piece] = []
    for sh, ps, ln in usable:
        tl, pos, end = target_len(sh, cfg, ec), ps, ps + ln
        while pos + shot_min <= end:
            seg = int(min(tl, end - pos))
            tail = end - pos - seg
            if 0 < tail < shot_min and seg + int(tail) <= shot_max:
                seg += int(tail)
            slots.append(Piece(sh, pos, seg, tl))
            pos += seg
    chosen: list[Piece] = []
    used: dict[int, int] = {}
    minbits: dict[int, int | None] = {}
    remaining = edit_sec
    cand = list(slots)
    while remaining >= shot_min and cand:
        prev = chosen[-1].shot if chosen else None
        best, best_key = None, None
        # Hard rule (was only a soft score penalty): while any shot has not been used yet, a second chunk of an already-used shot
        # is not a candidate, and a chunk that starts where a chosen chunk of the same clip ends (the next seconds of the same
        # shot) is the last resort. A static crowd shot cut into 3 s chunks looks like the same footage twice.
        fresh = [p for p in cand if used.get(p.shot.idx, 0) == 0]
        pool_c = fresh or [p for p in cand if not any(o.shot.clip == p.shot.clip and abs((o.start + o.length) - p.start) < 0.5 for o in chosen)] or cand
        for p in pool_c:
            sh = p.shot
            u = uniqueness(minbits.get(sh.idx), bool(chosen), ec)
            c, _ = continuity(prev, sh, ec)
            d = duration_fit(p.length, p.target, remaining)
            ss = size_run([x.shot.size for x in chosen], sh.size) if ec.use_size else 0
            t = total_score(ec, sh.q, u, c, d, used.get(sh.idx, 0), sh.rel, ss, sh.mem, sh.motion is not None and sh.motion < ec.static_ydif)
            key = (-round(t, 9), sh.idx, p.start)
            if best_key is None or key < best_key:
                best, best_key = p, key
        p = best
        p.length = min(p.length, remaining)
        chosen.append(p)
        remaining -= p.length
        used[p.shot.idx] = used.get(p.shot.idx, 0) + 1
        cand.remove(p)
        for sidx in {c.shot.idx for c in cand} | {p.shot.idx}:
            other = by_idx[sidx]
            if other.sig is not None and p.shot.sig is not None:
                b = _hamming(other.sig, p.shot.sig)
                old = minbits.get(sidx)
                minbits[sidx] = b if old is None else min(old, b)
    # time left over: lengthen pieces inside their own shot, one second at a time; last resort is V5.4's (the last piece takes the rest)
    left, progressed = remaining, True
    while left > 0 and chosen and progressed:
        progressed = False
        for p in chosen:
            if left <= 0:
                break
            end = p.start + p.length
            if end + 1 <= p.shot.e + 1e-9 and not any(o is not p and o.shot.clip == p.shot.clip and o.start < end + 1 and o.start + o.length > end
                                                        for o in chosen):
                p.length += 1
                p.extended = True
                left -= 1
                progressed = True
    if left > 0 and chosen:
        chosen[-1].length += left
        chosen[-1].trimmed_note = f"extended {left} s past the shot's end to meet the duration (as in V5.4)"
        stats["extended_past_shot_s"] = left
    for p in chosen:
        if p.extended and not p.trimmed_note:
            p.trimmed_note = "lengthened inside its own shot to meet the duration exactly"
    # rejected: every usable shot with no piece in the cut
    in_cut = {p.shot.idx for p in chosen}
    ec_rejected = []
    for sh in pool:
        if sh.idx in in_cut or sh.idx not in usable_ids:
            continue
        mb = minbits.get(sh.idx)
        if mb is not None and mb < 2 * cfg.dup_hamming:
            near_p = min((c for c in chosen if c.shot.sig is not None and sh.sig is not None), key=lambda c: _hamming(sh.sig, c.shot.sig), default=None)
            what = f"{near_p.shot.clip} {near_p.start:.1f} s" if near_p else "chosen footage"
            ec_rejected.append({"decision": "rejected", "code": "similar", "source": sh.clip, "from_s": round(sh.s, 2), "to_s": round(sh.e, 2),
                                "why": f"Rejected – excessive similarity to selected footage (closest chosen piece, {what}, differs by {mb} of {BITS} fingerprint bits)"})
        else:
            u = uniqueness(mb, bool(chosen), ec)
            ec_rejected.append({"decision": "rejected", "code": "not_needed", "source": sh.clip, "from_s": round(sh.s, 2), "to_s": round(sh.e, 2),
                                "why": f"Rejected – not needed: the requested duration was filled by footage with better combined scores "
                                       f"(this shot: quality {sh.q:.2f}, uniqueness {u:.2f}"
                                       + (", no story terms in its " + (sh.rel_from or "text") if ec.relevance_active and sh.rel == 0.0 else "") + ")"})
    return finish("SHOTS", "PLENTY", chosen, ec_rejected)


def _sequence(pieces: list[Piece], ec: EditorialConfig) -> list[Piece]:
    """Orders a set of pieces that are ALL used (the longer-piece case) without a shuffle: start from the best picture, then each next
    piece is the one that follows best (continuity) and repeats the last two pictures least (uniqueness). Ties: input order."""
    rest = list(pieces)
    if not rest:
        return rest
    first = max(rest, key=lambda p: (round(p.shot.q, 9), -pieces.index(p)))
    out = [first]
    rest.remove(first)
    while rest:
        recent = out[-2:]
        def key(p):
            c, _ = continuity(out[-1].shot, p.shot, ec)
            bits = [_hamming(p.shot.sig, r.shot.sig) for r in recent if p.shot.sig is not None and r.shot.sig is not None]
            u = min(1.0, min(bits) / ec.unique_full_bits) if bits else 0.5
            ss = size_run([x.shot.size for x in out], p.shot.size) if ec.use_size else 0
            mm = (-ec.memory_penalty if p.shot.mem < 0 else ec.memory_bonus if p.shot.mem > 0 else 0.0)
            return (-round(0.5 * c + 0.5 * u - ec.size_repeat_penalty * ss + mm, 9), pieces.index(p))
        nxt = min(rest, key=key)
        out.append(nxt)
        rest.remove(nxt)
    return out


# --- Story Order: a report, never a change ---------------------------------------------------------------

def review_story_order(plan: CutPlan, mats: list[Material], cfg: CutConfig | None = None, keeps: dict | None = None, probe=None,
                       motion_probe=None, ec: EditorialConfig | None = None) -> None:
    """Fills plan.decisions (kept whole / shortened / left out, with the reason) and plan.warnings. Reads the plan, changes nothing in
    plan.segments: the order, the trimming and the length are exactly what plan_story_order made."""
    cfg = (cfg or CutConfig()).sanitised()
    ec = ec or EditorialConfig()
    fr = _fr(mats)
    fps = float(mats[0].fps)
    by_src = {m.source: m for m in mats}
    all_shots = []
    for m in mats:
        for a, b in _shots(m, fr, cfg.shot_min):
            if b - a >= cfg.shot_min:
                all_shots.append((m.source, a, b))
    # which source shots the finished plan touches, in programme order
    used, t = [], 0.0
    for sg in plan.segments:
        s0, s1 = sg.in_frame / fps, sg.out_frame / fps
        for k, (src, a, b) in enumerate(all_shots):
            if src != sg.source:
                continue
            lo, hi = max(a, s0), min(b, s1)
            if hi - lo >= 0.5:
                hit = next((u for u in used if u["k"] == k), None)
                if hit:
                    hit["secs"] += hi - lo
                    hit["oe"] = max(hit["oe"], hi)
                else:
                    used.append({"k": k, "clip": src, "a": a, "b": b, "os": lo, "oe": hi, "secs": hi - lo, "prog": t + (lo - s0)})
        t += (s1 - s0)
    used.sort(key=lambda u: u["prog"])
    if probe is None:
        from .shotprobe import probe_shot as probe
    if motion_probe is None and ec.use_motion:
        from .shotmotion import probe_motion as motion_probe

    def measure(u):
        m = by_src[u["clip"]]
        try:
            sig, luma, sharp = probe(m, u["os"], u["oe"])
        except Exception:                                                   # noqa: BLE001
            sig, luma, sharp = None, None, None
        mv = None
        if ec.use_motion:
            try:
                mv = motion_probe(m, u["os"], u["oe"])
            except Exception:                                               # noqa: BLE001
                mv = None
        return sig, luma, sharp, mv
    with fut.ThreadPoolExecutor(max_workers=6) as ex:
        meas = list(ex.map(measure, used))

    warnings: list[dict] = []

    def warn(kind, msg, u, **extra):
        warnings.append({"type": kind, "message": msg, "source": u["clip"], "source_from_s": round(u["os"], 2),
                         "programme_from_s": round(u["prog"], 2), **extra})

    for i, (u, (sig, luma, sharp, mv)) in enumerate(zip(used, meas)):
        u["sig"], u["luma"], u["sharp"], u["motion"] = sig, luma, sharp, mv
        why = flag_why(luma, sharp, cfg)
        if why and ec.low_quality_flag:
            warn("low_quality", f"Warning – low-quality footage: {why}. Kept in its original position (Story Order does not move or remove footage for quality).", u)
        if sig is not None:
            for j in range(i):
                o = used[j]
                if o.get("sig") is not None and _hamming(sig, o["sig"]) <= cfg.dup_hamming:
                    warn("repeated_similar", f"Warning – repeated similar shots: looks like {o['clip']} {o['os']:.1f} s at {o['prog']:.1f} s in the programme "
                                             f"({_hamming(sig, o['sig'])} of {BITS} fingerprint bits apart). Both kept, order unchanged.", u)
                    break
        if u["secs"] < cfg.shot_min - 0.05:
            warn("short_shot", f"Warning – unusually short shot: only {u['secs']:.1f} s of the story order is from this shot.", u)
        if mv is not None and u["secs"] >= ec.long_static_seconds and mv < ec.static_ydif:
            warn("long_static", f"Warning – unusually long static shot: {u['secs']:.1f} s with almost no movement (motion {mv:.2f}).", u)
        if i:
            p = used[i - 1]
            contiguous = p["clip"] == u["clip"] and abs(p["oe"] - u["os"]) < 0.5
            if not contiguous and p.get("luma") is not None and luma is not None and abs(p["luma"] - luma) >= ec.abrupt_luma_jump:
                warn("abrupt_transition", f"Warning – abrupt visual transition: brightness jumps from {p['luma']:.0f} to {luma:.0f} "
                                          f"between {p['prog']:.1f} s and {u['prog']:.1f} s in the programme.", u)

    # shots shorter than the minimum are not in the story order (V3 rule): say so, with where they were
    short_dropped = []
    for m in mats:
        for fa, fb in m.scenes:
            a, b = _sec(fr, fa), _sec(fr, fb)
            if b - a < cfg.shot_min and not any(x[0] == m.source and abs(x[1] - a) < 0.05 for x in all_shots):
                short_dropped.append((m.source, a, b))
    for src, a, b in short_dropped[:40]:
        warnings.append({"type": "short_shot", "source": src, "source_from_s": round(a, 2), "programme_from_s": None,
                         "message": f"Warning – unusually short shot: {src} {a:.1f}-{b:.1f} s ({b - a:.1f} s) is under the {cfg.shot_min} s minimum and is not in "
                                    "the story order (V3 rule, unchanged)."})

    # what happened to every shot: kept whole, shortened, left out
    lo_map = {(x["source"], round(x["from_s"], 1)): x["why"] for x in plan.left_out}
    decisions, use_by_k = [], {u["k"]: u for u in used}
    for k, (src, a, b) in enumerate(all_shots):
        whole = b - a
        u = use_by_k.get(k)
        base = {"source": src, "shot_from_s": round(a, 2), "shot_to_s": round(b, 2)}
        if u is None:
            why = lo_map.get((src, round(a, 1)), "no room left in the length asked")
            decisions.append({**base, "decision": "excluded", "reason": f"Excluded – {why} (existing proportional rule; order unchanged)"})
        elif u["secs"] >= whole - 0.3:
            decisions.append({**base, "decision": "kept_whole", "seconds": round(u["secs"], 2),
                              "reason": "Kept whole – protected or fits the length without trimming"})
        else:
            decisions.append({**base, "decision": "shortened", "seconds": round(u["secs"], 2), "from_seconds": round(whole, 2),
                              "reason": f"Shortened – {u['secs']:.1f} s kept of {whole:.1f} s (existing proportional trim to fill the length)"})
    plan.decisions = decisions
    plan.warnings = warnings
    counts: dict[str, int] = {}
    for w in warnings:
        counts[w["type"]] = counts.get(w["type"], 0) + 1
    plan.stats["review"] = {"shots_in_story": len(used), "shortened": sum(1 for d in decisions if d["decision"] == "shortened"),
                            "excluded": sum(1 for d in decisions if d["decision"] == "excluded"), "warnings": counts,
                            "motion_measured": sum(1 for u in used if u.get("motion") is not None)}
