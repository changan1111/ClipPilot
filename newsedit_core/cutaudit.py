"""Editing intelligence, stage 1b: an independent check of every piece of an Auto Shots, One Block or Story Order plan.

The planners (autocut.py) choose the pieces. This module looks at the finished plan the way a reviewer would and writes, for every
piece: why it is there, the picture measurements behind it, a confidence 0..1 and a review flag; for the whole plan: the length
against what was asked, repeated footage, and how much of the material was used. It also lists the shots that were left out and why.
Because it does not trust the planner, it can disagree with it, and a person can read both. Same input, same log.
No model and no network: only the brightness, sharpness and fingerprint measurements Auto Shots already uses (shotprobe).
"""
from __future__ import annotations

import concurrent.futures as fut
from fractions import Fraction

from .autocut import CutConfig, Material, _hamming

LOW_CONFIDENCE = 0.55
NEAR_LIMIT = 0.75                # a measurement close to a limit: a mild doubt, not a flag
EDGE_CLEARANCE = 0.25            # a shot change this close to a piece's start or end is not "inside" it


def _scene_index(m: Material, frame: int) -> int:
    for i, (a, b) in enumerate(m.scenes):
        if a <= frame < b:
            return i
    return -1


def _overlaps(a0: int, a1: int, b0: int, b1: int) -> bool:
    return a0 < b1 and b0 < a1


def audit_cut(mats: list[Material], segments, *, mode: str, plan_mode: str, cfg: CutConfig | None = None,
              requested_seconds: float | None = None, keeps: dict | None = None, left_out: list | None = None,
              probe=None, decisions: list | None = None) -> tuple[list[dict], dict, list[str]]:
    """-> (log, checks, notes). `mode` is 'auto', 'block' or 'story_order'; `plan_mode` the planner's label (SHOTS, LONG, FULL,
    SPLIT, ORDER, BLOCK). `keeps` = {source: [(start_frame, end_frame)]}. `probe(material, s, e) -> (fingerprint, luma, sharpness)`."""
    cfg = (cfg or CutConfig()).sanitised()
    by_src = {m.source: m for m in mats}
    fps = mats[0].fps
    fpsf = float(fps)
    keeps = keeps or {}
    segs = list(segments)
    if probe is None:
        from .shotprobe import probe_shot as probe

    def measure(sg):
        m = by_src[sg.source]
        try:
            return probe(m, sg.in_frame / fpsf, sg.out_frame / fpsf)
        except Exception:                                   # noqa: BLE001 - a picture that cannot be measured is reported, not fatal
            return (None, None, None)
    with fut.ThreadPoolExecutor(max_workers=6) as ex:
        probes = list(ex.map(measure, segs))

    log, seen_sigs, used = [], [], []
    t = 0
    for i, (sg, (sig, luma, sharp)) in enumerate(zip(segs, probes)):
        m = by_src[sg.source]
        secs = sg.length / fpsf
        ev: dict = {"source": sg.source, "source_from_s": round(sg.in_frame / fpsf, 2), "source_to_s": round(sg.out_frame / fpsf, 2)}
        doubts: list[tuple[float, str]] = []                # (confidence, what)
        protected = any(_overlaps(sg.in_frame, sg.out_frame, a, b) for a, b in keeps.get(sg.source, []))
        scene_i = _scene_index(m, (sg.in_frame + sg.out_frame) // 2)
        scene = m.scenes[scene_i] if scene_i >= 0 else None

        # picture
        if luma is None and sharp is None:
            doubts.append((0.8, "the picture could not be measured"))
        if luma is not None:
            ev["brightness"] = round(luma, 1)
            if luma < cfg.dark_limit:
                doubts.append((0.35, "too dark"))
            elif luma > cfg.bright_limit:
                doubts.append((0.35, "blown out"))
            elif luma < cfg.dark_limit + 8 or luma > cfg.bright_limit - 8:
                doubts.append((NEAR_LIMIT, "brightness close to the limit"))
        if sharp is not None:
            ev["sharpness"] = round(sharp, 1)
            if sharp < cfg.sharp_limit:
                doubts.append((0.35, "blurred"))
            elif sharp < cfg.sharp_limit * 1.5:
                doubts.append((NEAR_LIMIT, "sharpness close to the limit"))
        # a different shot that looks the same
        if sig is not None:
            for j, (psig, psrc, pscene) in enumerate(seen_sigs):
                if (psrc, pscene) != (sg.source, scene_i) and _hamming(sig, psig) <= cfg.dup_hamming:
                    ev["looks_like_piece"] = j + 1
                    doubts.append((0.3, f"looks like piece {j + 1}"))
                    break
            seen_sigs.append((sig, sg.source, scene_i))
        # the same footage twice
        for j, (psrc, a, b) in enumerate(used):
            if psrc == sg.source and _overlaps(sg.in_frame, sg.out_frame, a, b):
                ev["repeats_piece"] = j + 1
                doubts.append((0.2, f"repeats footage already used in piece {j + 1}"))
                break
        used.append((sg.source, sg.in_frame, sg.out_frame))
        # shot change inside the piece
        if mode != "block":
            inside = [a for a, _ in m.scenes if sg.in_frame + EDGE_CLEARANCE * fpsf < a < sg.out_frame - EDGE_CLEARANCE * fpsf]
            if inside:
                ev["shot_changes_inside"] = len(inside)
                doubts.append((0.8, "contains an original shot change"))
        # length
        short = secs < cfg.shot_min - 0.05
        if mode == "auto" and plan_mode == "SHOTS" and short and i != len(segs) - 1:
            doubts.append((0.6, f"shorter than the {cfg.shot_min} s minimum piece"))

        if mode == "block":
            reason = "whole shot, kept at full length (nothing trimmed or dropped)"
        elif mode == "story_order":
            whole = (scene[1] - scene[0]) / fpsf if scene else None
            if whole:
                ev["shot_seconds"] = round(whole, 2)
            reason = ("shot in story order, kept whole" if whole and abs(whole - secs) < 0.3
                      else "shot in story order, trimmed in proportion to fill the length" + (f" ({secs:.1f} s of {whole:.1f} s)" if whole else ""))
        else:
            reason = {"SHOTS": "piece of a good shot; shots are mixed in a seeded random order",
                      "LONG": "limited material: a longer piece from each shot",
                      "FULL": "little material: all of it is used"}.get(plan_mode, "piece chosen by Auto Shots")
            mine = [d for d in (decisions or []) if d.get("decision") == "selected" and d.get("scores")
                    and d["source"] == sg.source and d["from_s"] < sg.out_frame / fpsf - 0.01 and d["to_s"] > sg.in_frame / fpsf + 0.01]
            if mine:                                        # V6: say what was really decided, with the numbers
                reason = " | ".join(dict.fromkeys(r for d in mine[:2] for r in d["reasons"][:2]))
                ev["scores"] = mine[0]["scores"]
        if protected:
            reason = "protected part: you asked to keep this"
            ev["protected"] = True

        conf = min([c for c, _ in doubts], default=1.0)
        if protected:                                       # the editor decided: keep the evidence, do not second-guess it
            conf = max(conf, 0.9)
        review = conf < LOW_CONFIDENCE
        entry = {"piece": i + 1, "programme_from_s": round(t / fpsf, 2), "seconds": round(secs, 2), "source": sg.source,
                 "reason": reason, "evidence": ev, "confidence": round(conf, 2), "review": review}
        if doubts:
            entry["doubts"] = [d for _, d in doubts]
        log.append(entry)
        t += sg.length

    total_s = t / fpsf
    per_src: dict[str, float] = {}
    for sg in segs:
        per_src[sg.source] = per_src.get(sg.source, 0.0) + sg.length / fpsf
    weights = sum(e["seconds"] for e in log) or 1.0
    checks = {"pieces": len(log), "to_review": sum(1 for e in log if e["review"]),
              "average_confidence": round(sum(e["confidence"] * e["seconds"] for e in log) / weights, 2),
              "planned_seconds": round(total_s, 2),
              "repeated_footage": sum(1 for e in log if "repeats_piece" in e["evidence"]),
              "picture_doubts": sum(1 for e in log if any(d in ("too dark", "blown out", "blurred") for d in e.get("doubts", []))),
              "sources_used": len(per_src), "sources_given": len(mats),
              "largest_source_share": round(max(per_src.values()) / total_s, 2) if per_src and total_s else 0.0,
              "left_out": len(left_out or [])}
    if requested_seconds and mode != "block":
        checks["requested_seconds"] = round(float(requested_seconds), 2)
        checks["length_ok"] = abs(total_s - float(requested_seconds)) <= 1.0
    review = [f"{e['programme_from_s']:g} s" for e in log if e["review"]][:6]
    note = f"checks: {checks['pieces']} piece(s), {checks['planned_seconds']:g} s"
    if "length_ok" in checks:
        note += f" of {checks['requested_seconds']:g} s asked" + ("" if checks["length_ok"] else " (OUT OF LENGTH by more than 1 s)")
    note += f"; {checks['repeated_footage']} repeated, {checks['picture_doubts']} with a picture problem"
    if checks["left_out"]:
        note += f"; {checks['left_out']} shot(s) left out"
    note += f"; average confidence {checks['average_confidence']:.2f}"
    note += f"; look at the piece(s) at {', '.join(review)}" if review else "; nothing flagged for review"
    return log, checks, [note]
