"""V7.2: learn the house editing style from finished videos.

    python -m newsedit_core learn scan     FOLDER [--workers N] [--limit N]   one time: read the best videos, save the numbers (resumable)
    python -m newsedit_core learn report   FOLDER                             write PATTERNS.md and patterns.json from the saved numbers
    python -m newsedit_core learn feedback FOLDER [--clippilot-dir DIR]          daily: read new pairs (ClipPilot cut + editor's final cut)
    python -m newsedit_core learn suggest  FOLDER                             write SUGGESTIONS.md: what editors keep changing
    python -m newsedit_core learn replacements FOLDER [--clippilot-dir DIR]      V7.3: shot by shot, which shots editors replace and why (REPLACEMENTS.md)

FOLDER (the learning folder) looks like:
    best_videos/<story type>/...        the best finished videos (scan reads these; the folder itself is used when there is no best_videos)
    feedback/clippilot/<story type>/...    the cut ClipPilot made (copy it here)
    feedback/final/<story type>/...     the same story after the editor finished it (same file name, or the name contains it)
    _learning/                          everything learned: videos.jsonl, feedback.jsonl, patterns.json (do not edit; safe to back up)
    PATTERNS.md, SUGGESTIONS.md         the two reports to read

FOLDER holds one sub-folder per story type (news_package, interview, ...) with the best finished videos in it. A file named
`editor__anything.mp4` also records the editor (the text before the first double underscore).

What is measured for each video (finished video only, so this is STYLE, not "what was thrown away"):
    shot lengths and the opener length (scene cuts, ffmpeg scene filter), cuts per minute, shot size mix (close / medium / wide from the
    size of a face in the middle frame of each shot; only when scikit-image is installed), programme loudness (LUFS, loudness range),
    and the share of silence.
Nothing in the videos is changed. The numbers go to FOLDER/_learning/videos.jsonl, one line per video, written as each video finishes,
so a stopped or crashed scan continues where it stopped: videos already read (same path, size and date) are skipped.
No network, no model download. Nothing here changes how ClipPilot cuts: the report is for a person to read and decide.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from . import shotsize
from .proc import run

VIDEO_EXT = {".mp4", ".mov", ".mxf", ".mkv", ".avi", ".m4v", ".mpg", ".mpeg", ".wmv", ".webm"}
STATE_DIR = "_learning"
RECORDS = "videos.jsonl"
SCENE_THRESHOLD = 0.35          # ffmpeg scene score; a clean cut between two shots is far above this, motion and light changes are below
MIN_SHOT_S = 0.4                # two "cuts" closer than this are one (flash, dissolve)
MAX_SIZED_SHOTS = 40            # face-size measure is taken for at most this many shots per video (spread evenly)
SILENCE_DB = -35
SILENCE_MIN_S = 0.4
SCHEMA = 1


# ---- reading one video ---------------------------------------------------------------------------------------------------------

def _probe_duration(path: Path) -> tuple[float, float | None]:
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=avg_frame_rate", "-select_streams", "v:0",
             "-of", "json", str(path)], timeout=60)
    if r.returncode != 0:
        raise RuntimeError("cannot read the file")
    d = json.loads(r.stdout or "{}")
    dur = float((d.get("format") or {}).get("duration") or 0)
    fps = None
    try:
        n, m = ((d.get("streams") or [{}])[0].get("avg_frame_rate") or "0/1").split("/")
        fps = float(n) / float(m) if float(m) else None
    except (ValueError, ZeroDivisionError):
        pass
    if dur <= 0:
        raise RuntimeError("no duration")
    return dur, fps


def parse_scene_times(stderr: str) -> list[float]:
    """Seconds of the cuts from ffmpeg's showinfo lines."""
    return [float(m) for m in re.findall(r"pts_time:([0-9.]+)", stderr)]


def cuts_to_shots(cuts: list[float], duration: float) -> list[tuple[float, float]]:
    """Cut times -> (start, end) shots; cuts closer than MIN_SHOT_S to the previous one are dropped."""
    pts = [0.0]
    for t in sorted(cuts):
        if MIN_SHOT_S <= t - pts[-1] and duration - t >= MIN_SHOT_S:
            pts.append(t)
    pts.append(duration)
    return [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]


def parse_audio(stderr: str, duration: float) -> dict:
    """Integrated loudness, loudness range and the share of silence from the ebur128 summary and silencedetect lines."""
    out = {"lufs": None, "lra": None, "silence_share": None}
    tail = stderr[stderr.rfind("Summary:"):] if "Summary:" in stderr else ""
    m = re.search(r"I:\s+(-?[0-9.]+)\s+LUFS", tail)
    if m:
        out["lufs"] = float(m.group(1))
    m = re.search(r"LRA:\s+(-?[0-9.]+)\s+LU", tail)
    if m:
        out["lra"] = float(m.group(1))
    total = sum(float(x) for x in re.findall(r"silence_duration:\s*([0-9.]+)", stderr))
    if duration > 0 and ("silence_start" in stderr or "Summary:" in stderr):
        out["silence_share"] = round(min(1.0, total / duration), 3)
    return out


def _sizes(path: Path, shots: list[tuple[float, float]]) -> list[str | None]:
    """Shot size per shot (None = no face found / not measured); only the first MAX_SIZED_SHOTS evenly spread shots are looked at."""
    from . import scene
    n = len(shots)
    pick = list(range(n)) if n <= MAX_SIZED_SHOTS else sorted({int(i * n / MAX_SIZED_SHOTS) for i in range(MAX_SIZED_SHOTS)})
    out: list[str | None] = [None] * n
    for i in pick:
        s, e = shots[i]
        g = scene.grab_gray(path, (s + e) / 2)
        if g is None:
            continue
        hs = scene.face_heights(g)
        out[i] = shotsize.classify(max(hs) / g.shape[0]) if hs else None
    return out


def detect_shots(path) -> tuple[float, float | None, list[tuple[float, float]]]:
    """(duration, fps, [(start, end), ...]) of a finished video, shots found by the ffmpeg scene filter. Raises on a file that cannot be read."""
    path = Path(path)
    dur, fps = _probe_duration(path)
    v = run(["ffmpeg", "-hide_banner", "-nostdin", "-i", str(path), "-an", "-vf",
             f"scale=320:-2,select='gt(scene,{SCENE_THRESHOLD})',showinfo", "-f", "null", "-"], timeout=120 + 4 * dur)
    if v.returncode != 0:
        raise RuntimeError("picture could not be decoded")
    return dur, fps, cuts_to_shots(parse_scene_times(v.stderr), dur)


def read_video(path, with_sizes: bool = True) -> dict:
    """All the numbers for one finished video. Raises on a file that cannot be read."""
    path = Path(path)
    dur, fps, shots = detect_shots(path)
    budget = 120 + 4 * dur
    a = run(["ffmpeg", "-hide_banner", "-nostdin", "-i", str(path), "-vn", "-af",
             f"ebur128=peak=true,silencedetect=n={SILENCE_DB}dB:d={SILENCE_MIN_S}", "-f", "null", "-"], timeout=budget)
    audio = parse_audio(a.stderr, dur) if a.returncode == 0 else {"lufs": None, "lra": None, "silence_share": None}
    sizes = _sizes(path, shots) if with_sizes and shotsize.available() else [None] * len(shots)
    lens = [round(e - s, 2) for s, e in shots]
    return {"duration": round(dur, 2), "fps": round(fps, 3) if fps else None, "shots": len(shots), "shot_lengths": lens,
            "opener_s": lens[0] if lens else None, "sizes": sizes, **audio}


def _worker(args):
    rel, full, with_sizes = args
    try:
        return rel, read_video(full, with_sizes), None
    except Exception as e:                                       # noqa: BLE001 - one bad file never stops the scan
        return rel, None, f"{type(e).__name__}: {e}"


# ---- the scan --------------------------------------------------------------------------------------------------------------------

def story_and_editor(rel: Path) -> tuple[str, str | None]:
    story = rel.parts[0] if len(rel.parts) > 1 else "all"
    stem = rel.stem
    editor = stem.split("__", 1)[0] if "__" in stem else None
    return story, editor


def key_of(path: Path, root: Path) -> str:
    st = path.stat()
    return f"{path.relative_to(root).as_posix()}|{st.st_size}|{int(st.st_mtime)}"


def load_records(root: Path) -> list[dict]:
    p = root / STATE_DIR / RECORDS
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue                                         # a half-written last line after a crash
    return out


def source_dir(root: Path) -> Path:
    """Where the best videos are: FOLDER/best_videos when it exists, else FOLDER itself."""
    return root / "best_videos" if (root / "best_videos").is_dir() else root


def find_videos(root: Path) -> list[Path]:
    skip = {STATE_DIR, "feedback"}
    return sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO_EXT and not skip & set(p.relative_to(root).parts))


def scan(root, workers: int | None = None, limit: int | None = None, with_sizes: bool = True, out=sys.stderr) -> dict:
    root = Path(root)
    src = source_dir(root)
    state = root / STATE_DIR
    state.mkdir(exist_ok=True)
    done = {r["key"] for r in load_records(root) if r.get("schema") == SCHEMA}
    todo = [p for p in find_videos(src) if key_of(p, src) not in done]
    if limit:
        todo = todo[:limit]
    workers = workers or max(1, (os.cpu_count() or 2) // 2)
    print(f"{len(done)} already read, {len(todo)} to read, {workers} at a time", file=out)
    ok = bad = 0
    t0 = time.monotonic()
    with open(state / RECORDS, "a", encoding="utf-8") as f, ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {}
        for p in todo:
            futs[ex.submit(_worker, (p.relative_to(src).as_posix(), str(p), with_sizes))] = p
        try:
            for n, fut in enumerate(as_completed(futs), 1):
                p = futs[fut]
                rel, data, err = fut.result()
                story, editor = story_and_editor(Path(rel))
                rec = {"schema": SCHEMA, "key": key_of(p, src), "file": rel, "story": story, "editor": editor}
                if err:
                    rec["error"] = err
                    bad += 1
                else:
                    rec.update(data)
                    ok += 1
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                if n % 20 == 0 or n == len(todo):
                    el = time.monotonic() - t0
                    eta = el / n * (len(todo) - n)
                    print(f"  {n}/{len(todo)} read ({bad} failed), about {eta / 60:.0f} min left", file=out)
        except KeyboardInterrupt:
            print("stopped: run the same command again to continue", file=out)
            for fut in futs:
                fut.cancel()
            return {"ok": ok, "failed": bad, "stopped": True}
    return {"ok": ok, "failed": bad, "stopped": False}


# ---- the report ------------------------------------------------------------------------------------------------------------------

def _pct(v: list[float], q: float):
    if not v:
        return None
    s = sorted(v)
    k = (len(s) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 2)


def _group_stats(recs: list[dict]) -> dict:
    pooled = [x for r in recs for x in r["shot_lengths"]]
    openers = [r["opener_s"] for r in recs if r.get("opener_s")]
    per_min = [60.0 * (r["shots"] - 1) / r["duration"] for r in recs if r["duration"] > 0]
    sizes = [s for r in recs for s in r["sizes"] if s]
    mix = {k: round(sizes.count(k) / len(sizes), 3) for k in ("close", "medium", "wide")} if sizes else None
    lufs = [r["lufs"] for r in recs if r.get("lufs") is not None]
    lra = [r["lra"] for r in recs if r.get("lra") is not None]
    sil = [r["silence_share"] for r in recs if r.get("silence_share") is not None]
    return {
        "videos": len(recs),
        "duration_s": {"p25": _pct([r["duration"] for r in recs], .25), "median": _pct([r["duration"] for r in recs], .5),
                       "p75": _pct([r["duration"] for r in recs], .75)},
        "shot_length_s": {"p10": _pct(pooled, .1), "p25": _pct(pooled, .25), "median": _pct(pooled, .5), "p75": _pct(pooled, .75),
                          "p90": _pct(pooled, .9)},
        "opener_s": {"p25": _pct(openers, .25), "median": _pct(openers, .5), "p75": _pct(openers, .75)},
        "cuts_per_minute": {"p25": _pct(per_min, .25), "median": _pct(per_min, .5), "p75": _pct(per_min, .75)},
        "shot_size_mix": mix,
        "shots_with_size": len(sizes),
        "loudness_lufs": {"median": _pct(lufs, .5), "p10": _pct(lufs, .1), "p90": _pct(lufs, .9)},
        "loudness_range_lu": {"median": _pct(lra, .5)},
        "silence_share": {"median": _pct(sil, .5)},
    }


def build_patterns(records: list[dict]) -> dict:
    good = [r for r in records if not r.get("error") and r.get("schema") == SCHEMA and r.get("shot_lengths")]
    out = {"videos_read": len(good), "videos_failed": sum(1 for r in records if r.get("error")), "by_story": {}, "by_editor": {},
           "all": _group_stats(good) if good else None, "notes": []}
    for story in sorted({r["story"] for r in good}):
        out["by_story"][story] = _group_stats([r for r in good if r["story"] == story])
    for ed in sorted({r["editor"] for r in good if r["editor"]}):
        rs = [r for r in good if r["editor"] == ed]
        if len(rs) >= 5:
            out["by_editor"][ed] = _group_stats(rs)
    for story, st in out["by_story"].items():
        if st["videos"] < 100:
            out["notes"].append(f"{story}: only {st['videos']} videos; below about 200 the numbers move a lot with each added video")
    if good and not any(r.get("sizes") and any(r["sizes"]) for r in good):
        out["notes"].append("no shot sizes: scikit-image is not installed or no faces were found (pip install -r requirements-vision.txt)")
    return out


def _fmt(v, unit=""):
    return "-" if v is None else f"{v}{unit}"


def render_markdown(p: dict) -> str:
    L = ["# Editing patterns from finished videos", "",
         f"{p['videos_read']} videos read, {p['videos_failed']} could not be read.", "",
         "This is how your finished videos ARE cut. It does not show what editors threw away. Numbers are medians with the middle half "
         "(25% to 75%) in brackets.", ""]

    def block(title, st):
        s, o, c = st["shot_length_s"], st["opener_s"], st["cuts_per_minute"]
        L.append(f"## {title} ({st['videos']} videos)")
        L.append(f"- Length of a video: {_fmt(st['duration_s']['median'], ' s')} ({_fmt(st['duration_s']['p25'])} to {_fmt(st['duration_s']['p75'])})")
        L.append(f"- Shot length: {_fmt(s['median'], ' s')} ({_fmt(s['p25'])} to {_fmt(s['p75'])}); 1 in 10 shots shorter than {_fmt(s['p10'], ' s')}, "
                 f"1 in 10 longer than {_fmt(s['p90'], ' s')}")
        L.append(f"- Opener (first shot): {_fmt(o['median'], ' s')} ({_fmt(o['p25'])} to {_fmt(o['p75'])})")
        L.append(f"- Cuts per minute: {_fmt(c['median'])} ({_fmt(c['p25'])} to {_fmt(c['p75'])})")
        if st["shot_size_mix"]:
            m = st["shot_size_mix"]
            L.append(f"- Shot sizes (of the {st['shots_with_size']} shots with a face): close {m['close']:.0%}, medium {m['medium']:.0%}, wide {m['wide']:.0%}")
        L.append(f"- Loudness: {_fmt(st['loudness_lufs']['median'], ' LUFS')} (9 in 10 between {_fmt(st['loudness_lufs']['p10'])} and "
                 f"{_fmt(st['loudness_lufs']['p90'])}), range {_fmt(st['loudness_range_lu']['median'], ' LU')}")
        L.append(f"- Silence: {_fmt(st['silence_share']['median'])} of the time")
        L.append("")

    if p["all"]:
        block("All videos", p["all"])
    for k, v in p["by_story"].items():
        block(f"Story type: {k}", v)
    for k, v in p["by_editor"].items():
        block(f"Editor: {k}", v)
    if p["notes"]:
        L += ["## Read this"] + [f"- {n}" for n in p["notes"]] + [""]
    return "\n".join(L)


def report(root) -> dict:
    root = Path(root)
    p = build_patterns(load_records(root))
    state = root / STATE_DIR
    state.mkdir(exist_ok=True)
    (state / "patterns.json").write_text(json.dumps(p, indent=2, ensure_ascii=False), encoding="utf-8")
    (root / "PATTERNS.md").write_text(render_markdown(p), encoding="utf-8")
    return p


# ---- daily feedback: ClipPilot's cut against the editor's final cut -------------------------------------------------------------------

FEEDBACK = "feedback.jsonl"
MIN_PAIRS = 10                  # fewer pairs than this: no suggestion is made, only the numbers are shown
CONSISTENT = 0.70               # a change must go the same way in at least this share of the stories to be called a habit


def _norm(stem: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", stem.lower())


def match_final(clippilot_path: Path, finals: list[Path]) -> Path | None:
    """The editor's final for a ClipPilot cut: same file name, else the one whose name contains the other (story_final.mp4 for story.mp4)."""
    k = _norm(clippilot_path.stem)
    exact = [f for f in finals if _norm(f.stem) == k]
    if exact:
        return exact[0]
    part = [f for f in finals if k and (k in _norm(f.stem) or (_norm(f.stem) and _norm(f.stem) in k))]
    return part[0] if len(part) == 1 else None            # two possible finals: not guessed


def load_feedback(root: Path) -> list[dict]:
    p = Path(root) / STATE_DIR / FEEDBACK
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def feedback(root, clippilot_dir=None, with_sizes: bool = True, out=sys.stderr) -> dict:
    """Read every new pair: a ClipPilot cut (feedback/clippilot or clippilot_dir) and the editor's final (feedback/final). Pairs already read are skipped;
    a final whose ClipPilot cut is missing, or that matches two, is reported and tried again next time."""
    root = Path(root)
    fb = root / "feedback"
    kdir = Path(clippilot_dir) if clippilot_dir else fb / "clippilot"
    fdir = fb / "final"
    (root / STATE_DIR).mkdir(exist_ok=True)
    finals = find_videos(fdir) if fdir.is_dir() else []
    clippilot = find_videos(kdir) if kdir.is_dir() else []
    done = {r["key"] for r in load_feedback(root)}
    res = {"new": 0, "failed": 0, "unmatched": [], "already": 0}
    with open(root / STATE_DIR / FEEDBACK, "a", encoding="utf-8") as f:
        for fin in finals:
            rel = fin.relative_to(fdir)
            story, _ = story_and_editor(rel)
            key = key_of(fin, fdir)
            if key in done:
                res["already"] += 1
                continue
            same_story = [k for k in clippilot if story == "all" or story_and_editor(k.relative_to(kdir))[0] in (story, "all")]
            k = None
            for cand in same_story:
                if match_final(cand, [fin]):
                    k = cand
                    break
            if k is None:
                res["unmatched"].append(rel.as_posix())
                continue
            try:
                a, b = read_video(k, with_sizes), read_video(fin, with_sizes)
            except Exception as e:                           # noqa: BLE001
                res["failed"] += 1
                print(f"  could not read {rel}: {e}", file=out)
                continue
            f.write(json.dumps({"schema": SCHEMA, "key": key, "story": story, "name": rel.as_posix(), "clippilot_file": k.name,
                                "date": time.strftime("%Y-%m-%d"), "clippilot": a, "final": b}, ensure_ascii=False) + "\n")
            f.flush()
            res["new"] += 1
    return res


def _med(v: list[float]):
    return round(statistics.median(v), 2) if v else None


def _pair_changes(r: dict) -> dict:
    k, f = r["clippilot"], r["final"]
    kl, fl = k["shot_lengths"], f["shot_lengths"]
    out = {}
    if k["duration"] > 0:
        out["duration_pct"] = 100.0 * (f["duration"] - k["duration"]) / k["duration"]
    if k.get("opener_s") and f.get("opener_s"):
        out["opener_s"] = f["opener_s"] - k["opener_s"]
    if kl and fl and statistics.median(kl) > 0:
        out["shot_len_pct"] = 100.0 * (statistics.median(fl) - statistics.median(kl)) / statistics.median(kl)
    kc = 60.0 * (k["shots"] - 1) / k["duration"] if k["duration"] > 0 else None
    fc = 60.0 * (f["shots"] - 1) / f["duration"] if f["duration"] > 0 else None
    if kc is not None and fc is not None and kc > 0:
        out["cuts_pct"] = 100.0 * (fc - kc) / kc
    if k.get("lufs") is not None and f.get("lufs") is not None:
        out["lufs"] = f["lufs"] - k["lufs"]
    return out


# (key, label, unit, smallest median change worth mentioning, "more"/"less" words)
CHANGES = [
    ("duration_pct", "Length of the story", "%", 5.0, ("longer", "shorter")),
    ("opener_s", "Opener (first shot)", " s", 0.5, ("longer", "shorter")),
    ("shot_len_pct", "Typical shot length", "%", 10.0, ("longer", "shorter")),
    ("cuts_pct", "Cuts per minute", "%", 10.0, ("more", "fewer")),
    ("lufs", "Loudness", " LU", 1.0, ("louder", "quieter")),
]


def build_suggestions(pairs: list[dict], patterns: dict | None = None) -> dict:
    out = {"pairs": len(pairs), "by_story": {}, "all": None}
    groups = {"all": pairs}
    for st in sorted({p["story"] for p in pairs}):
        groups[st] = [p for p in pairs if p["story"] == st]
    for name, rs in groups.items():
        ch = [_pair_changes(r) for r in rs]
        g = {"pairs": len(rs), "changes": {}, "habits": []}
        for key, label, unit, floor, words in CHANGES:
            v = [c[key] for c in ch if key in c]
            if not v:
                continue
            up = sum(1 for x in v if x > 0) / len(v)
            down = sum(1 for x in v if x < 0) / len(v)
            m = statistics.median(v)
            g["changes"][key] = {"median": round(m, 2), "share_up": round(up, 2), "share_down": round(down, 2), "n": len(v)}
            if len(v) >= MIN_PAIRS and abs(m) >= floor and max(up, down) >= CONSISTENT:
                way = words[0] if m > 0 else words[1]
                share = up if m > 0 else down
                g["habits"].append(f"{label}: the final is {way} than ClipPilot's cut in {share:.0%} of {len(v)} stories "
                                   f"(middle change {m:+.1f}{unit}).")
        if name == "all":
            out["all"] = g
        else:
            out["by_story"][name] = g
    # ClipPilot's own cuts against the best videos
    out["clippilot_vs_best"] = {}
    if patterns:
        for st in sorted({p["story"] for p in pairs}):
            best = patterns.get("by_story", {}).get(st)
            ks = [p["clippilot"] for p in pairs if p["story"] == st]
            if best and ks:
                mine = _group_stats(ks)
                out["clippilot_vs_best"][st] = {"best": {"opener": best["opener_s"]["median"], "shot": best["shot_length_s"]["median"],
                                                       "cuts": best["cuts_per_minute"]["median"]},
                                             "clippilot": {"opener": mine["opener_s"]["median"], "shot": mine["shot_length_s"]["median"],
                                                        "cuts": mine["cuts_per_minute"]["median"]}}
    return out


def render_suggestions(s: dict) -> str:
    L = ["# What editors change in ClipPilot's cuts", "",
         f"{s['pairs']} stories compared (ClipPilot cut against the editor's final). A habit is listed only when at least {MIN_PAIRS} stories "
         f"show it and at least {CONSISTENT:.0%} of them go the same way.", "",
         "This compares two finished videos by their numbers. It shows WHAT changed (longer openers, more cuts), not WHICH shots were swapped. "
         "A person decides what to change in ClipPilot.", ""]
    for name, g in [("All stories", s["all"])] + [(f"Story type: {k}", v) for k, v in s["by_story"].items()]:
        if not g:
            continue
        L.append(f"## {name} ({g['pairs']} stories)")
        if g["habits"]:
            L += [f"- {h}" for h in g["habits"]]
        else:
            L.append(f"- No steady habit yet{' (fewer than ' + str(MIN_PAIRS) + ' stories)' if g['pairs'] < MIN_PAIRS else ''}.")
        for key, label, unit, _, _ in CHANGES:
            c = g["changes"].get(key)
            if c:
                L.append(f"  - {label}: middle change {c['median']:+}{unit}; longer/more in {c['share_up']:.0%}, shorter/less in {c['share_down']:.0%}")
        L.append("")
    if s["clippilot_vs_best"]:
        L += ["## ClipPilot's cuts against your best videos (middle values)", ""]
        for st, v in s["clippilot_vs_best"].items():
            b, k = v["best"], v["clippilot"]
            L.append(f"- {st}: opener {k['opener']} s (best videos {b['opener']} s); shot {k['shot']} s ({b['shot']} s); cuts/min {k['cuts']} ({b['cuts']})")
        L.append("")
    return "\n".join(L)


def suggest(root) -> dict:
    root = Path(root)
    pairs = [r for r in load_feedback(root) if r.get("schema") == SCHEMA and r.get("clippilot", {}).get("shot_lengths") and r.get("final", {}).get("shot_lengths")]
    pp = root / STATE_DIR / "patterns.json"
    patterns = json.loads(pp.read_text(encoding="utf-8")) if pp.exists() else None
    s = build_suggestions(pairs, patterns)
    (root / STATE_DIR).mkdir(exist_ok=True)
    (root / STATE_DIR / "suggestions.json").write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")
    (root / "SUGGESTIONS.md").write_text(render_suggestions(s), encoding="utf-8")
    return s


# ---- using what was learned: the numbers ClipPilot takes into its next cuts -----------------------------------------------------------

APPLIED = "applied.json"
MIN_VIDEOS_TO_APPLY = 100       # fewer best videos than this for a story type: nothing is applied
MIN_FINALS_TO_PREFER = 30       # from this many editor finals for a story type, the finals (latest FINALS_WINDOW) replace the best videos
FINALS_WINDOW = 200
SHOT_MIN_RANGE = (2, 12)        # whatever is learned, the shortest piece stays inside this
SHOT_MAX_RANGE = (3, 20)


def _cut_from_stats(st: dict) -> dict | None:
    s = st["shot_length_s"]
    if s["p25"] is None or s["p75"] is None:
        return None
    lo = int(max(SHOT_MIN_RANGE[0], min(SHOT_MIN_RANGE[1], round(s["p25"]))))
    hi = int(max(SHOT_MAX_RANGE[0], min(SHOT_MAX_RANGE[1], round(s["p75"]))))
    return {"shot_min": lo, "shot_max": max(hi, lo + 1)}


def build_applied(records: list[dict], pairs: list[dict]) -> dict:
    """What ClipPilot should use for the shortest and longest piece, per story type and for all: from the editors' finals when there are enough
    of them (newest FINALS_WINDOW), else from the best videos. Absolute targets from finished videos: nothing builds on an earlier change."""
    pat = build_patterns(records)
    out = {"stories": {}, "all": None, "made": time.strftime("%Y-%m-%d %H:%M")}

    def pick(name, best_stats, finals):
        if len(finals) >= MIN_FINALS_TO_PREFER:
            st, src, n = _group_stats(finals[-FINALS_WINDOW:]), "editors' finals", len(finals[-FINALS_WINDOW:])
        elif best_stats and best_stats["videos"] >= MIN_VIDEOS_TO_APPLY:
            st, src, n = best_stats, "best videos", best_stats["videos"]
        else:
            return None
        cut = _cut_from_stats(st)
        return None if cut is None else {**cut, "source": src, "videos": n, "shot_length_s": st["shot_length_s"]}

    ordered = sorted(pairs, key=lambda r: r.get("date", ""))
    for story, st in pat["by_story"].items():
        out["stories"][story] = pick(story, st, [r["final"] for r in ordered if r["story"] == story])
    out["all"] = pick("all", pat["all"], [r["final"] for r in ordered])
    return out


def write_applied(root) -> dict:
    root = Path(root)
    pairs = [r for r in load_feedback(root) if r.get("schema") == SCHEMA and r.get("final", {}).get("shot_lengths")]
    a = build_applied(load_records(root), pairs)
    try:                                                         # V7.3: habits from the shot-by-shot comparison (replace.py); never stops the rest
        from . import replace
        a["editorial"] = replace.applied_editorial(replace.load_records(root))
    except Exception:                                            # noqa: BLE001
        pass
    (root / STATE_DIR).mkdir(exist_ok=True)
    tmp = root / STATE_DIR / (APPLIED + ".tmp")
    tmp.write_text(json.dumps(a, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, root / STATE_DIR / APPLIED)                 # ClipPilot never sees a half-written file
    return a


def learned_cut(folder, story: str = "") -> dict | None:
    """For ClipPilot: {"shot_min": n, "shot_max": n, "source": ..., "videos": n} for this story type (or for all), or None. Never raises."""
    try:
        d = json.loads((Path(folder) / STATE_DIR / APPLIED).read_text(encoding="utf-8"))
        v = (d.get("stories") or {}).get(story) if story else None
        v = v or d.get("all")
        if v and isinstance(v.get("shot_min"), int) and isinstance(v.get("shot_max"), int) and v["shot_max"] >= v["shot_min"] >= 1:
            return v
    except (OSError, ValueError, AttributeError):
        pass
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="learn", description="learn the editing style from finished videos")
    sub = ap.add_subparsers(dest="what", required=True)
    s = sub.add_parser("scan", help="read every video once and save the numbers (can be stopped and continued)")
    s.add_argument("folder")
    s.add_argument("--workers", type=int, default=None, help="videos read at the same time (default: half the processor cores)")
    s.add_argument("--limit", type=int, default=None, help="read only this many new videos (to try it first)")
    s.add_argument("--no-sizes", action="store_true", help="skip the face-size measure (faster)")
    r = sub.add_parser("report", help="write PATTERNS.md and _learning/patterns.json from the saved numbers")
    r.add_argument("folder")
    fbp = sub.add_parser("feedback", help="daily: read new pairs (ClipPilot cut + editor's final) from FOLDER/feedback and write SUGGESTIONS.md")
    fbp.add_argument("folder")
    fbp.add_argument("--clippilot-dir", default=None, help="folder where ClipPilot's cuts already are (default: FOLDER/feedback/clippilot)")
    fbp.add_argument("--no-sizes", action="store_true")
    sg = sub.add_parser("suggest", help="write SUGGESTIONS.md from the pairs already read")
    sg.add_argument("folder")
    rp = sub.add_parser("replacements", help="V7.3: read new pairs shot by shot: which shots editors replace, and why (REPLACEMENTS.md)")
    rp.add_argument("folder")
    rp.add_argument("--clippilot-dir", default=None)
    rp.add_argument("--no-faces", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.folder)
    if not root.is_dir():
        print(f"error: {root} is not a folder", file=sys.stderr)
        return 2
    if a.what == "scan":
        res = scan(root, a.workers, a.limit, not a.no_sizes)
        print(f"read {res['ok']}, failed {res['failed']}")
        report(root)
        write_applied(root)
        print(f"report written: {root / 'PATTERNS.md'}")
        return 130 if res["stopped"] else 0
    if a.what == "replacements":
        from . import replace
        return replace.main([str(root)] + (["--clippilot-dir", a.clippilot_dir] if a.clippilot_dir else []) + (["--no-faces"] if a.no_faces else []))
    if a.what == "feedback":
        res = feedback(root, a.clippilot_dir, not a.no_sizes)
        s = suggest(root)
        try:                                                     # V7.3: the same pairs, shot by shot (a failure here never spoils the numbers above)
            from . import replace
            rr = replace.run_pairs(root, a.clippilot_dir, not a.no_sizes)
            replace.report(root)
            print(f"{rr['new']} pair(s) read shot by shot ({rr['unreliable']} not countable); written: {root / 'REPLACEMENTS.md'}")
        except Exception as e:                                   # noqa: BLE001
            print(f"shot-by-shot reading skipped: {type(e).__name__}: {e}", file=sys.stderr)
        write_applied(root)
        print(f"{res['new']} new pair(s) read, {res['already']} read before, {res['failed']} failed, {len(res['unmatched'])} final(s) without a ClipPilot cut")
        for u in res["unmatched"][:20]:
            print(f"  no ClipPilot cut found for: {u}")
        print(f"{s['pairs']} pairs in total; written: {root / 'SUGGESTIONS.md'}")
        return 0
    if a.what == "suggest":
        s = suggest(root)
        print(f"{s['pairs']} pairs in {root / 'SUGGESTIONS.md'}")
        return 0
    p = report(root)
    write_applied(root)
    print(f"{p['videos_read']} videos in {root / 'PATTERNS.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
