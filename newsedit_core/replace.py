"""V7.3: learn WHICH shots editors replace, WHY, and in what editorial context.

    python -m newsedit_core learn replacements FOLDER [--clippilot-dir DIR]     read new pairs shot by shot, write REPLACEMENTS.md

V7.2 compared a ClipPilot cut and the editor's final by numbers (longer openers, more cuts). This module lines the two videos up SHOT BY SHOT:

    kept       a shot of ClipPilot's cut that is also in the final (same footage, found again by its picture fingerprint)
    retimed    kept, but the editor made it clearly longer or shorter
    moved      kept, but in another place in the story
    replaced   a shot ClipPilot chose that is gone, with a different shot standing in its place (the editor's replacement)
    removed    a shot ClipPilot chose that is gone, with nothing in its place
    inserted   a shot in the final that ClipPilot did not have and that replaced nothing

For every replacement it records the shot that was dropped and the shot that took its place (size, movement, sharpness, exposure, faces,
how much it looks like the rest of the cut), the CONTEXT (opener / body / closer, the sizes and faces of the neighbours, story type, editor,
and, when the ClipPilot plan was saved next to the cut, ClipPilot's own reason and confidence), and the likely WHY.

THE WHY IS INFERRED. Nobody tells ClipPilot why an editor swapped a shot. A reason is listed only when the two shots really differ in
that way (a close-up put in place of a third wide shot in a row; a still picture replaced by one with movement). When nothing measurable differs the reason is
`no_measured_reason`. Reasons are evidence, not testimony.

Habits are not read from single replacements. For each trait (repeats the neighbour's size, still picture, looks like other shots in the cut, wide, soft,
badly exposed, opener, closer ...) the share of REPLACED shots that have it is set against the share of KEPT shots that have it. A trait is called a habit
only when replaced shots have it clearly more often (at least 15 points and 1.5 times as often), from at least MIN_EVENTS replacements across at
least MIN_STORIES stories. Pairs where fewer than MIN_MATCH_SHARE of ClipPilot's shots can be found again in the final (a complete re-cut, a re-grade, a
changed frame) are kept in the file but not counted.

Only two habits can change a cut, and only inside small limits (see applied_editorial): repeating a shot size, and still pictures. The rest stay in
REPLACEMENTS.md for a person to read. Nothing here changes a video.
"""
from __future__ import annotations

import bisect
import json
import re
import sys
import time
from pathlib import Path

import numpy as np

from . import learn, scene, shotsize

SCHEMA = 1
RECORDS = "replacements.jsonl"
SAME_BITS = 12              # fingerprint bits (of 64) that may differ for two pictures to count as the same shot
SIMILAR_BITS = 20           # closer than this = looks like the same scene / angle
LUMA_TOL = 45.0             # a flat picture has no fingerprint to speak of: its brightness must agree as well
RETIME_MIN_S = 1.0          # a kept shot is "retimed" when its length changes by this much AND ...
RETIME_MIN_PCT = 0.25       # ... by this share
MIN_MATCH_SHARE = 0.30
MIN_EVENTS = 30             # replacements with the trait known, before a habit is named
MIN_STORIES = 10            # stories the replacements come from
LIFT = 1.5
GAP = 0.15
STILL = 0.8                 # same scale as editorial.EditorialConfig.static_ydif / moving_ydif
MOVING = 4.0
EXPOSURE = (55.0, 200.0)    # same as editorial.EditorialConfig.comfortable_low / high
SOFT_RATIO = 0.7            # a shot this much softer than the median shot of its own cut is "soft"
SIZE_ORDER = {"close": 0, "medium": 1, "wide": 2}

# bounds on what can be applied to a cut (never more, however clear the habit)
SIZE_PENALTY = (0.12, 0.24)     # editorial.EditorialConfig.size_repeat_penalty: built-in value, highest learned value
STATIC_PENALTY = (0.0, 0.15)    # editorial.EditorialConfig.static_penalty: off, highest learned value


# ---- reading the pictures --------------------------------------------------------------------------------------------------------

def _pool(g: np.ndarray, rows: int, cols: int) -> np.ndarray:
    h, w = g.shape
    ys = np.linspace(0, h, rows + 1).astype(int)
    xs = np.linspace(0, w, cols + 1).astype(int)
    out = np.empty((rows, cols), dtype=np.float32)
    for r in range(rows):
        for c in range(cols):
            out[r, c] = g[ys[r]:max(ys[r + 1], ys[r] + 1), xs[c]:max(xs[c + 1], xs[c] + 1)].mean()
    return out


def dhash(g: np.ndarray) -> int:
    """64-bit difference hash of a grey frame (9 x 8 areas, left brighter than right)."""
    p = _pool(g, 8, 9)
    bits = 0
    for r in range(8):
        for c in range(8):
            bits = (bits << 1) | (1 if p[r, c] > p[r, c + 1] else 0)
    return bits


def bits_apart(a: int | None, b: int | None) -> int | None:
    return None if a is None or b is None else bin(a ^ b).count("1")


def describe_shot(path, s: float, e: float, faces: bool = True, grab=scene.grab_gray, detect=scene.face_heights) -> dict:
    """What can be measured about one shot of a finished video: fingerprint, brightness, sharpness, movement, face and shot size.
    Anything that cannot be measured is None (never guessed)."""
    mid = (s + e) / 2
    d = {"s": round(s, 2), "e": round(e, 2), "len": round(e - s, 2), "sig": None, "luma": None, "sharp": None, "motion": None,
         "faces": None, "size": None}
    g = grab(path, mid)
    if g is None:
        return d
    d["sig"] = dhash(g)
    d["luma"] = round(float(g.mean()), 1)
    small = g[::4, ::4].astype(np.float32)
    d["sharp"] = round(float(np.abs(np.diff(small, axis=1)).mean() + np.abs(np.diff(small, axis=0)).mean()), 2)
    if e - s >= 0.6:                                         # two frames 0.2 s apart: the same scale as ClipPilot's own movement measure (YDIF at 5 per second)
        a, b = grab(path, max(s, mid - 0.1)), grab(path, min(e - 0.04, mid + 0.1))
        if a is not None and b is not None and a.shape == b.shape:
            d["motion"] = round(float(np.abs(a[::4, ::4].astype(np.float32) - b[::4, ::4].astype(np.float32)).mean()), 3)
    if faces and shotsize.available():
        hs = detect(g)
        d["faces"] = len(hs)
        d["size"] = shotsize.classify(max(hs) / g.shape[0]) if hs else None
    return d


def read_shots(path, faces: bool = True) -> dict:
    """Every shot of a finished video with its measurements. Raises on a file that cannot be read."""
    dur, _fps, shots = learn.detect_shots(path)
    return {"duration": round(dur, 2), "shots": [{"i": i, **describe_shot(path, s, e, faces)} for i, (s, e) in enumerate(shots)]}


# ---- lining the two cuts up ------------------------------------------------------------------------------------------------------

def same_shot(a: dict, b: dict) -> int | None:
    """Fingerprint bits apart when the two shots are the same footage, else None."""
    h = bits_apart(a.get("sig"), b.get("sig"))
    if h is None or h > SAME_BITS:
        return None
    if a.get("luma") is not None and b.get("luma") is not None and abs(a["luma"] - b["luma"]) > LUMA_TOL:
        return None
    return h


def align(K: list[dict], F: list[dict]) -> dict:
    """Line up ClipPilot's shots (K) with the final's (F). Returns index lists:
    kept [(k, f, bits)], moved [(k, f, bits)], replaced [(k, f)], removed [k], inserted [f]."""
    n, m = len(K), len(F)
    cost = [[same_shot(K[i], F[j]) for j in range(m)] for i in range(n)]
    best = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):                           # most shots in the same order first, then the closest pictures
        for j in range(m - 1, -1, -1):
            b = max(best[i + 1][j], best[i][j + 1])
            if cost[i][j] is not None:
                b = max(b, best[i + 1][j + 1] + 1000 - cost[i][j])
            best[i][j] = b
    kept, i, j = [], 0, 0
    while i < n and j < m:
        h = cost[i][j]
        if h is not None and best[i][j] == best[i + 1][j + 1] + 1000 - h:
            kept.append((i, j, h))
            i += 1
            j += 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    ku = [x for x in range(n) if x not in {a for a, _, _ in kept}]
    fu = [x for x in range(m) if x not in {b for _, b, _ in kept}]
    moved, uk, uf = [], set(), set()
    for h, a, b in sorted((cost[a][b], a, b) for a in ku for b in fu if cost[a][b] is not None):
        if a not in uk and b not in uf:
            uk.add(a)
            uf.add(b)
            moved.append((a, b, h))
    ku = [x for x in ku if x not in uk]
    fu = [x for x in fu if x not in uf]
    ak, af = [a for a, _, _ in kept], [b for _, b, _ in kept]
    slot_k = {x: bisect.bisect(ak, x) for x in ku}           # the gap between two shots that were kept
    slot_f = {x: bisect.bisect(af, x) for x in fu}
    replaced, removed, inserted = [], [], []
    for slot in sorted(set(slot_k.values()) | set(slot_f.values())):
        ks = [x for x in ku if slot_k[x] == slot]
        fs = [x for x in fu if slot_f[x] == slot]
        replaced += list(zip(ks, fs))
        removed += ks[len(fs):]
        inserted += fs[len(ks):]
    return {"kept": kept, "moved": moved, "replaced": replaced, "removed": removed, "inserted": inserted}


# ---- what a shot is like, and why it may have been swapped -----------------------------------------------------------------------

def _median(v):
    v = sorted(v)
    return v[len(v) // 2] if v else None


def traits(K: list[dict], i: int, med_sharp: float | None) -> dict:
    """Yes / no / None (not measured) for each thing a shot can be, seen from inside ClipPilot's cut."""
    k = K[i]
    nb = [x for x in (K[i - 1] if i else None, K[i + 1] if i + 1 < len(K) else None) if x]
    nb_sizes = [x["size"] for x in nb if x.get("size")]
    near = [bits_apart(k.get("sig"), o.get("sig")) for j, o in enumerate(K) if j != i]
    near = [x for x in near if x is not None]
    return {
        "repeats_size": (k["size"] in nb_sizes) if k.get("size") and nb_sizes else None,
        "still": (k["motion"] < STILL) if k.get("motion") is not None else None,
        "moving": (k["motion"] >= MOVING) if k.get("motion") is not None else None,
        "repeats_look": (min(near) <= SIMILAR_BITS) if near and k.get("sig") is not None else None,
        "has_face": (k["faces"] > 0) if k.get("faces") is not None else None,
        "wide": (k["size"] == "wide") if k.get("size") else None,
        "soft": (k["sharp"] < SOFT_RATIO * med_sharp) if k.get("sharp") is not None and med_sharp else None,
        "bad_exposure": (not EXPOSURE[0] <= k["luma"] <= EXPOSURE[1]) if k.get("luma") is not None else None,
        "opener": i == 0,
        "closer": i == len(K) - 1,
    }


TRAIT_TEXT = {
    "repeats_size": "the same shot size as the shot next to it",
    "still": "a still picture",
    "moving": "a moving picture",
    "repeats_look": "a picture like another shot in the same cut",
    "has_face": "a person's face in view",
    "wide": "a wide shot",
    "soft": "a soft (less sharp) picture",
    "bad_exposure": "a picture that is too dark or too bright",
    "opener": "the opening shot",
    "closer": "the closing shot",
}


def explain(k: dict, p: dict, kt: dict, bits: int | None, nearest_other: int | None) -> list[dict]:
    """Likely reasons a shot k of ClipPilot's cut was replaced by shot p of the final. Only differences that were measured; [] never, the last
    resort is no_measured_reason. kt = traits(k); nearest_other = bits between p and the closest OTHER shot of ClipPilot's cut."""
    out = []

    def add(code, text):
        out.append({"code": code, "text": text})

    if kt.get("repeats_size") and p.get("size") and p["size"] != k["size"]:
        add("same_size_in_a_row", f"ClipPilot put a {k['size']} shot next to another {k['size']}; the editor used a {p['size']} shot")
    if kt.get("still") and p.get("motion") is not None and p["motion"] >= 2 * STILL and p["motion"] > k["motion"] + 1.0:
        add("still_for_movement", "a still picture was replaced by one with movement")
    if kt.get("moving") and p.get("motion") is not None and p["motion"] < MOVING / 2:
        add("movement_for_calm", "a moving picture was replaced by a calmer one")
    if k.get("sharp") and p.get("sharp") and p["sharp"] >= 1.3 * k["sharp"]:
        add("sharper", "the replacement is clearly sharper")
    if kt.get("bad_exposure") and p.get("luma") is not None and EXPOSURE[0] <= p["luma"] <= EXPOSURE[1]:
        add("better_exposure", "a too dark or too bright picture was replaced by a well exposed one")
    if kt.get("repeats_look") and (nearest_other is None or nearest_other > SIMILAR_BITS):
        add("less_repetitive", "the dropped shot looked like another shot in the cut; the replacement does not")
    if p.get("faces") and k.get("faces") == 0:
        add("person_added", "a person is in view in the replacement and was not in the dropped shot")
    if k.get("faces") and p.get("faces") == 0:
        add("person_removed", "the dropped shot showed a person; the replacement is footage without one (a cutaway)")
    if k.get("len") and p.get("len"):
        if p["len"] <= 0.6 * k["len"]:
            add("shorter_piece", f"the replacement runs {p['len']:.1f} s against {k['len']:.1f} s")
        elif p["len"] >= 1.6 * k["len"]:
            add("longer_piece", f"the replacement runs {p['len']:.1f} s against {k['len']:.1f} s")
    if bits is not None and bits <= SIMILAR_BITS:
        add("same_scene_other_moment", "the replacement looks like the dropped shot (same scene or angle, another moment or take)")
    return out or [{"code": "no_measured_reason", "text": "nothing measured differs between the two shots"}]


# ---- one pair --------------------------------------------------------------------------------------------------------------------

def plan_sidecar_path(clippilot_path) -> Path:
    p = Path(clippilot_path)
    return p.with_name(p.stem + ".plan.json")


def write_plan_sidecar(plan: dict, path) -> None:
    """Save what ClipPilot knew about each piece next to its cut (plan = the `plan` of a finished plan job). The reasons then travel with the
    video, and the learning can tell which of ClipPilot's own reasons editors keep overruling."""
    keep = {"pieces": plan.get("pieces") or [], "items": plan.get("items") or [], "mode": plan.get("mode")}
    Path(path).write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")


def read_plan_sidecar(clippilot_path) -> dict | None:
    try:
        d = json.loads(plan_sidecar_path(clippilot_path).read_text(encoding="utf-8"))
        return d if isinstance(d.get("pieces"), list) and isinstance(d.get("items"), list) else None
    except (OSError, ValueError, AttributeError):
        return None


def _attach_plan(K: list[dict], sidecar: dict | None) -> None:
    """ClipPilot's reason and confidence for the piece each shot sits in (matched by time in the programme)."""
    if not sidecar:
        return
    t, spans = 0.0, []
    for n, pc in enumerate(sidecar["pieces"]):
        sec = float(pc.get("seconds") or 0)
        spans.append((t, t + sec, n))
        t += sec
    for k in K:
        mid = (k["s"] + k["e"]) / 2
        n = next((x for a, b, x in spans if a <= mid < b), None)
        it = sidecar["items"][n] if n is not None and n < len(sidecar["items"]) else None
        if it:
            k["clippilot_reason"] = str(it.get("reason") or "")[:200]
            k["clippilot_confidence"] = it.get("confidence")
            k["clippilot_review"] = bool(it.get("review"))


def _position(i: int, n: int) -> str:
    return "opener" if i == 0 else "closer" if i == n - 1 and n > 1 else "body"


def analyse_pair(clippilot: dict, final: dict, story: str = "all", editor: str | None = None) -> dict:
    """The shot-by-shot comparison of one ClipPilot cut and the editor's final: both are read_shots() results."""
    K, F = clippilot["shots"], final["shots"]
    n = len(K)
    al = align(K, F)
    status = {i: "kept" for i, _, _ in al["kept"]}
    for i, j, _ in al["kept"]:
        a, b = K[i]["len"], F[j]["len"]
        if abs(b - a) >= RETIME_MIN_S and abs(b - a) >= RETIME_MIN_PCT * a:
            status[i] = "retimed"
    status.update({i: "moved" for i, _, _ in al["moved"]})
    status.update({i: "replaced" for i, _ in al["replaced"]})
    status.update({i: "removed" for i in al["removed"]})
    found = len(al["kept"]) + len(al["moved"])
    share = round(found / n, 3) if n else 0.0
    sharps = [k["sharp"] for k in K if k.get("sharp") is not None]
    med_sharp = _median(sharps)
    tr = [traits(K, i, med_sharp) for i in range(n)]
    shots = []
    for i, k in enumerate(K):
        rec = {"pos": i, "of": n, "status": status.get(i, "removed"), "len": k["len"], "size": k.get("size"), "motion": k.get("motion"),
               "position": _position(i, n), "traits": tr[i]}
        for x in ("clippilot_reason", "clippilot_confidence", "clippilot_review"):
            if x in k:
                rec[x] = k[x]
        shots.append(rec)
    events = []
    for i, j in al["replaced"]:
        k, p = K[i], F[j]
        others = [bits_apart(p.get("sig"), o.get("sig")) for jj, o in enumerate(K) if jj != i]
        others = [x for x in others if x is not None]
        bits = bits_apart(k.get("sig"), p.get("sig"))
        prev = K[i - 1] if i else None
        nxt = K[i + 1] if i + 1 < n else None
        events.append({
            "pos": i, "of": n, "story": story,
            "dropped": {x: k.get(x) for x in ("len", "size", "motion", "sharp", "luma", "faces")},
            "replacement": {x: p.get(x) for x in ("len", "size", "motion", "sharp", "luma", "faces")},
            "size_move": (f"{k['size']}>{p['size']}" if k.get("size") and p.get("size") and k["size"] != p["size"] else None),
            "bits_apart": bits,
            "why": explain(k, p, tr[i], bits, min(others) if others else None),
            "context": {"position": _position(i, n), "prev_size": prev.get("size") if prev else None, "next_size": nxt.get("size") if nxt else None,
                        "next_to_face": any(x is not None and x.get("faces") for x in (prev, nxt)),
                        "clippilot_reason": k.get("clippilot_reason"), "clippilot_confidence": k.get("clippilot_confidence"),
                        "story": story, "editor": editor}})
    counts = {s: sum(1 for v in status.values() if v == s) for s in ("kept", "retimed", "moved", "replaced", "removed")}
    counts["inserted"] = len(al["inserted"])
    return {"clippilot_shots": n, "final_shots": len(F), "counts": counts, "match_share": share,
            "reliable": bool(n >= 3 and share >= MIN_MATCH_SHARE), "shots": shots, "events": events}


# ---- the daily run ---------------------------------------------------------------------------------------------------------------

def load_records(root) -> list[dict]:
    p = Path(root) / learn.STATE_DIR / RECORDS
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def run_pairs(root, clippilot_dir=None, faces: bool = True, out=sys.stderr) -> dict:
    """Read every pair not read before (a ClipPilot cut and the editor's final) shot by shot. Same folders and matching as `learn feedback`."""
    root = Path(root)
    fb = root / "feedback"
    kdir = Path(clippilot_dir) if clippilot_dir else fb / "clippilot"
    fdir = fb / "final"
    (root / learn.STATE_DIR).mkdir(exist_ok=True)
    finals = learn.find_videos(fdir) if fdir.is_dir() else []
    clippilot = learn.find_videos(kdir) if kdir.is_dir() else []
    done = {r["key"] for r in load_records(root) if r.get("schema") == SCHEMA}
    res = {"new": 0, "failed": 0, "unmatched": [], "already": 0, "unreliable": 0}
    with open(root / learn.STATE_DIR / RECORDS, "a", encoding="utf-8") as f:
        for fin in finals:
            rel = fin.relative_to(fdir)
            story, editor = learn.story_and_editor(rel)
            key = learn.key_of(fin, fdir)
            if key in done:
                res["already"] += 1
                continue
            k = next((c for c in clippilot if (story == "all" or learn.story_and_editor(c.relative_to(kdir))[0] in (story, "all"))
                      and learn.match_final(c, [fin])), None)
            if k is None:
                res["unmatched"].append(rel.as_posix())
                continue
            try:
                a, b = read_shots(k, faces), read_shots(fin, faces)
                _attach_plan(a["shots"], read_plan_sidecar(k))
                an = analyse_pair(a, b, story, editor)
            except Exception as e:                           # noqa: BLE001 - one bad pair never stops the run
                res["failed"] += 1
                print(f"  could not read {rel}: {e}", file=out)
                continue
            f.write(json.dumps({"schema": SCHEMA, "key": key, "story": story, "editor": editor, "name": rel.as_posix(), "clippilot_file": k.name,
                                "date": time.strftime("%Y-%m-%d"), **an}, ensure_ascii=False) + "\n")
            f.flush()
            res["new"] += 1
            res["unreliable"] += 0 if an["reliable"] else 1
    return res


# ---- what the pairs add up to ----------------------------------------------------------------------------------------------------

def _rate(rep: int, tot: int):
    return round(rep / tot, 3) if tot else None


def _group(recs: list[dict]) -> dict:
    """Totals, rates, the replaced-against-kept comparison of every trait, reasons and size moves for a set of RELIABLE pairs."""
    stories = len(recs)
    shots = [s for r in recs for s in r["shots"]]
    events = [e for r in recs for e in r["events"]]
    cnt = {s: sum(1 for x in shots if x["status"] == s) for s in ("kept", "retimed", "moved", "replaced", "removed")}
    cnt["inserted"] = sum(r["counts"]["inserted"] for r in recs)
    g = {"stories": stories, "clippilot_shots": len(shots), "counts": cnt, "replace_rate": _rate(cnt["replaced"], len(shots)),
         "by_position": {}, "by_size": {}, "contrast": {}, "reasons": {}, "size_moves": {}, "clippilot_reasons": {}, "habits": []}
    for pos in ("opener", "body", "closer"):
        sub = [x for x in shots if x["position"] == pos]
        g["by_position"][pos] = {"shots": len(sub), "replaced": sum(1 for x in sub if x["status"] == "replaced"),
                                 "rate": _rate(sum(1 for x in sub if x["status"] == "replaced"), len(sub))}
    for size in ("close", "medium", "wide"):
        sub = [x for x in shots if x.get("size") == size]
        g["by_size"][size] = {"shots": len(sub), "replaced": sum(1 for x in sub if x["status"] == "replaced"),
                              "rate": _rate(sum(1 for x in sub if x["status"] == "replaced"), len(sub))}
    for t in TRAIT_TEXT:
        rep = [x for x in shots if x["status"] == "replaced" and x["traits"].get(t) is not None]
        kep = [x for x in shots if x["status"] in ("kept", "retimed", "moved") and x["traits"].get(t) is not None]
        if not rep or not kep:
            continue
        rs = sum(1 for x in rep if x["traits"][t]) / len(rep)
        ks = sum(1 for x in kep if x["traits"][t]) / len(kep)
        in_stories = sum(1 for r in recs if any(x["status"] == "replaced" and x["traits"].get(t) for x in r["shots"]))
        lift = (rs / ks) if ks > 0 else (float("inf") if rs > 0 else 1.0)
        habit = len(rep) >= MIN_EVENTS and in_stories >= MIN_STORIES and rs - ks >= GAP and lift >= LIFT
        g["contrast"][t] = {"replaced_n": len(rep), "kept_n": len(kep), "replaced_share": round(rs, 3), "kept_share": round(ks, 3),
                            "lift": round(min(lift, 99.0), 2), "stories": in_stories, "habit": habit}
        if habit:
            g["habits"].append(f"Replaced shots are {TRAIT_TEXT[t]} in {rs:.0%} of {len(rep)} replacements, against {ks:.0%} of the shots that were kept "
                               f"({lift:.1f} times as often; {in_stories} stories).")
    for e in events:
        for w in e["why"]:
            g["reasons"][w["code"]] = g["reasons"].get(w["code"], 0) + 1
        if e["size_move"]:
            g["size_moves"][e["size_move"]] = g["size_moves"].get(e["size_move"], 0) + 1
    g["reason_events"] = len(events)
    by_reason: dict[str, list] = {}
    for x in shots:
        if x.get("clippilot_reason"):
            by_reason.setdefault(re.sub(r"[0-9.]+", "#", x["clippilot_reason"])[:90], []).append(x["status"])
    for key, st in by_reason.items():
        if len(st) >= 10:
            g["clippilot_reasons"][key] = {"shots": len(st), "replaced": st.count("replaced"), "rate": _rate(st.count("replaced"), len(st))}
    return g


def build_replacements(recs: list[dict]) -> dict:
    good = [r for r in recs if r.get("schema") == SCHEMA and r.get("shots")]
    reliable = [r for r in good if r.get("reliable")]
    out = {"pairs": len(good), "reliable_pairs": len(reliable), "unreliable": [r["name"] for r in good if not r.get("reliable")][:50],
           "all": _group(reliable) if reliable else None, "by_story": {}, "notes": []}
    for st in sorted({r["story"] for r in reliable}):
        out["by_story"][st] = _group([r for r in reliable if r["story"] == st])
    if out["unreliable"]:
        out["notes"].append(f"{len(good) - len(reliable)} pair(s) not counted: fewer than {MIN_MATCH_SHARE:.0%} of ClipPilot's shots could be found again in the final "
                            "(a complete re-cut, a re-grade or a changed frame)")
    if reliable and not any(x["traits"].get("has_face") is not None for r in reliable for x in r["shots"]):
        out["notes"].append("no shot sizes or faces: scikit-image is not installed (pip install -r requirements-vision.txt)")
    return out


def render_markdown(p: dict) -> str:
    L = ["# Which shots editors replace, and why", "",
         f"{p['pairs']} stories compared shot by shot; {p['reliable_pairs']} counted.", "",
         "A replaced shot is one ClipPilot chose that is gone from the final, with a different shot in its place. The REASONS below are inferred from what can be "
         "measured in the two shots; nobody told ClipPilot why. A trait is called a habit only when replaced shots have it clearly more often than kept shots "
         f"(at least {GAP:.0%} points and {LIFT} times as often, from at least {MIN_EVENTS} replacements in at least {MIN_STORIES} stories).", ""]
    for name, g in [("All stories", p["all"])] + [(f"Story type: {k}", v) for k, v in p["by_story"].items()]:
        if not g:
            continue
        c = g["counts"]
        L.append(f"## {name} ({g['stories']} stories, {g['clippilot_shots']} ClipPilot shots)")
        L.append(f"- Kept {c['kept']}, retimed {c['retimed']}, moved {c['moved']}, **replaced {c['replaced']}** ({g['replace_rate']:.0%} of ClipPilot's shots)"
                 if g["replace_rate"] is not None else "- no shots")
        L.append(f"- Removed with nothing in their place: {c['removed']}; added by the editor: {c['inserted']}")
        bp = g["by_position"]
        L.append("- Replaced by place in the story: " + "; ".join(f"{k} {v['rate']:.0%} of {v['shots']}" for k, v in bp.items() if v["rate"] is not None))
        bs = {k: v for k, v in g["by_size"].items() if v["rate"] is not None}
        if bs:
            L.append("- Replaced by shot size: " + "; ".join(f"{k} {v['rate']:.0%} of {v['shots']}" for k, v in bs.items()))
        if g["habits"]:
            L += [f"- HABIT: {h}" for h in g["habits"]]
        else:
            L.append("- No steady habit yet.")
        if g["size_moves"]:
            L.append("- What size took the place of what: " + ", ".join(f"{k.replace('>', ' to ')} {n}" for k, n in sorted(g["size_moves"].items(), key=lambda x: -x[1])))
        if g["reasons"]:
            L.append(f"- Likely reasons (of {g['reason_events']} replacements; one replacement can have several): "
                     + ", ".join(f"{k} {n}" for k, n in sorted(g["reasons"].items(), key=lambda x: -x[1])))
        if g["clippilot_reasons"]:
            L.append("- ClipPilot's own reason for a shot, and how often editors replaced it:")
            L += [f"  - {k}: {v['rate']:.0%} of {v['shots']}" for k, v in sorted(g["clippilot_reasons"].items(), key=lambda x: -(x[1]["rate"] or 0))[:8]]
        L.append("")
    if p["notes"]:
        L += ["## Read this"] + [f"- {n}" for n in p["notes"]] + [""]
    return "\n".join(L)


def report(root) -> dict:
    root = Path(root)
    p = build_replacements(load_records(root))
    (root / learn.STATE_DIR).mkdir(exist_ok=True)
    (root / learn.STATE_DIR / "replacements.json").write_text(json.dumps(p, indent=2, ensure_ascii=False), encoding="utf-8")
    (root / "REPLACEMENTS.md").write_text(render_markdown(p), encoding="utf-8")
    return p


# ---- using it: two small, bounded changes to how ClipPilot scores shots -------------------------------------------------------------

def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _knobs(g: dict | None) -> dict | None:
    """From one group's habits to settings of EditorialConfig, absolute numbers (never built on an earlier result)."""
    if not g:
        return None
    out = {}
    c = (g.get("contrast") or {})
    if c.get("repeats_size", {}).get("habit"):
        out["size_repeat_penalty"] = round(_clamp(SIZE_PENALTY[0] * min(2.0, max(1.0, c["repeats_size"]["lift"])), *SIZE_PENALTY), 3)
    if c.get("still", {}).get("habit"):
        out["static_penalty"] = round(_clamp(0.05 * min(3.0, max(1.0, c["still"]["lift"])), *STATIC_PENALTY), 3)
    return out or None


def applied_editorial(recs: list[dict]) -> dict:
    p = build_replacements(recs)
    return {"all": _knobs(p["all"]), "stories": {k: _knobs(v) for k, v in p["by_story"].items()}, "pairs": p["reliable_pairs"],
            "made": time.strftime("%Y-%m-%d %H:%M")}


ALLOWED = {"size_repeat_penalty": SIZE_PENALTY, "static_penalty": STATIC_PENALTY}


def learned_editorial(folder, story: str = "") -> dict | None:
    """For ClipPilot: {"size_repeat_penalty": x, "static_penalty": y} (either may be missing) for this story type (or all), or None. Never raises;
    every number is forced back inside its bounds."""
    try:
        d = json.loads((Path(folder) / learn.STATE_DIR / learn.APPLIED).read_text(encoding="utf-8")).get("editorial") or {}
        v = (d.get("stories") or {}).get(story) if story else None
        v = v or d.get("all")
        if not isinstance(v, dict):
            return None
        out = {k: round(_clamp(float(v[k]), *ALLOWED[k]), 3) for k in ALLOWED if isinstance(v.get(k), (int, float)) and not isinstance(v.get(k), bool)}
        return out or None
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="learn replacements", description="which shots editors replace, and why")
    ap.add_argument("folder")
    ap.add_argument("--clippilot-dir", default=None)
    ap.add_argument("--no-faces", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.folder)
    if not root.is_dir():
        print(f"error: {root} is not a folder", file=sys.stderr)
        return 2
    res = run_pairs(root, a.clippilot_dir, not a.no_faces)
    p = report(root)
    learn.write_applied(root)
    print(f"{res['new']} new pair(s) read shot by shot, {res['already']} read before, {res['failed']} failed, {len(res['unmatched'])} final(s) without a ClipPilot cut, "
          f"{res['unreliable']} not countable")
    print(f"{p['reliable_pairs']} of {p['pairs']} pairs counted; written: {root / 'REPLACEMENTS.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
