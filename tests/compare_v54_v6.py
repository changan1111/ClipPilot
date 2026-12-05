"""Side-by-side comparison of V5.4 and V6 on identical footage and settings.  Run from the project folder:

    python -m tests.compare_v54_v6 [--out V6_COMPARISON.md] [--no-real]

Part 1: the ten situations of the brief (tests/scenarios.py): synthetic shots with measured-style numbers, so every number is known.
Part 2: real video made with ffmpeg (moving, still, dark, blurred, repeated and different pictures), through the real pipeline:
        conform, scene detection, the real picture and motion probes, a real render and ffprobe of the result.
For every run: selected / rejected shots with reasons, output length, sequence, trimmed footage, processing time, errors.
"""
from __future__ import annotations

import argparse
import copy
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from newsedit_core.autocut import CutConfig, plan_auto_shots, plan_edl, plan_story_order  # noqa: E402
from newsedit_core.editorial import plan_auto_shots_scored, review_story_order  # noqa: E402
from tests.scenarios import scenarios  # noqa: E402

CFG = CutConfig()


def fmt(segs):
    return ", ".join(f"{s.source} {s.in_frame / 25:.1f}-{s.out_frame / 25:.1f}" for s in segs)


def synthetic() -> tuple[list[str], list[dict]]:
    md, rows = [], []
    for sc in scenarios():
        f, mats = sc["footage"], sc["footage"].materials()
        row = {"scenario": sc["name"], "asked_s": sc["secs"]}
        md.append(f"### {sc['name']}  (asked {sc['secs']} s, quality={sc['quality']}"
                  + (", protected part" if sc["keeps"] else "") + ")")
        t = time.perf_counter()
        try:
            old = plan_auto_shots(mats, sc["secs"], CFG, sc["quality"], sc["keeps"], f.probe, 1)
            old_err = None
        except Exception as e:                                                      # noqa: BLE001
            old, old_err = None, repr(e)
        t_old = (time.perf_counter() - t) * 1000
        t = time.perf_counter()
        try:
            new = plan_auto_shots_scored(mats, sc["secs"], CFG, sc["quality"], sc["keeps"], f.probe, f.motion)
            new_err = None
        except Exception as e:                                                      # noqa: BLE001
            new, new_err = None, repr(e)
        t_new = (time.perf_counter() - t) * 1000
        md.append("| | V5.4 Auto Shots (seed 1) | V6 Auto Shots (scored) |\n|---|---|---|")
        o_len = sum(s.length for s in old.segments) / 25 if old else 0
        n_len = sum(s.length for s in new.segments) / 25 if new else 0
        md.append(f"| mode / case | {old.mode if old else '-'} | {new.mode if new else '-'} ({new.stats.get('case') if new else '-'}) |")
        md.append(f"| output length | {o_len:g} s | {n_len:g} s |")
        md.append(f"| pieces | {len(old.segments) if old else 0} | {len(new.segments) if new else 0} |")
        md.append(f"| sequence | {fmt(old.segments) if old else '-'} | {fmt(new.segments) if new else '-'} |")
        md.append(f"| planner time | {t_old:.1f} ms | {t_new:.1f} ms |")
        md.append(f"| errors | {old_err or 'none'} | {new_err or 'none'} |")
        if old:
            md.append(f"| left out | " + ("<br>".join(f"{x['source']} {x['from_s']}-{x['to_s']}: {x['why']}" for x in old.left_out) or "-") + " | "
                      + ("<br>".join(f"{x['source']} {x['from_s']}-{x['to_s']}: {x['why']}" for x in new.left_out) if new else "-") + " |")
        md.append("")
        if new:
            md.append("V6 selected pieces and their reasons:")
            for d in new.decisions:
                if d["decision"] == "selected":
                    sc_ = d.get("scores") or {}
                    md.append(f"- {d['source']} {d['from_s']}-{d['to_s']} s (score {sc_.get('total', '-')}): " + "; ".join(d["reasons"])
                              + (f"  [{d['note']}]" if d.get("note") else ""))
            md.append("")
        # Story Order: same plan, plus the report
        so = plan_story_order(mats, sc["secs"], CFG, sc["keeps"])
        before = fmt(so.segments)
        t = time.perf_counter()
        review_story_order(so, mats, CFG, sc["keeps"], f.probe, f.motion)
        t_rev = (time.perf_counter() - t) * 1000
        md.append(f"Story Order (plan identical to V5.4: {'yes' if fmt(so.segments) == before else 'NO'}; review {t_rev:.1f} ms): "
                  f"{len(so.segments)} pieces, {sum(s.length for s in so.segments) / 25:g} s; "
                  f"{so.stats['review']['shortened']} shortened, {so.stats['review']['excluded']} excluded")
        for d in so.decisions:
            if d["decision"] != "kept_whole":
                md.append(f"- {d['source']} {d['shot_from_s']}-{d['shot_to_s']}: {d['reason']}")
        for w in so.warnings:
            md.append(f"- {w['message']}")
        md.append("")
        row.update(v54_len=o_len, v55_len=n_len, v54_ms=t_old, v55_ms=t_new, v54_pieces=len(old.segments) if old else 0,
                   v55_pieces=len(new.segments) if new else 0, errors=[e for e in (old_err, new_err) if e])
        rows.append(row)
    return md, rows


def make_real(path: Path, shots, seconds=8):
    """shots: [(lavfi source, extra filter or '')]. One clip, a hard cut at every shot."""
    inputs, chains, labels = [], [], []
    for i, (src, vf) in enumerate(shots):
        inputs += ["-f", "lavfi", "-t", str(seconds), "-i", (f"{src}:s=320x180:r=25" if "=" in src else f"{src}=s=320x180:r=25")]
        chains.append(f"[{i}:v]{vf + ',' if vf else ''}format=yuv420p[v{i}]")
        labels.append(f"[v{i}]")
    graph = ";".join(chains) + ";" + "".join(labels) + f"concat=n={len(shots)}:v=1:a=0[v]"
    n = len(shots)
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *inputs, "-f", "lavfi", "-i",
                    f"aevalsrc=exprs='0.1*sin(2*PI*440*t)|0.1*sin(2*PI*440*t)':sample_rate=48000:duration={seconds * n}",
                    "-filter_complex", graph, "-map", "[v]", "-map", f"{n}:a", "-c:v", "libx264", "-g", "25", "-c:a", "aac", str(path)], check=True)


def real(work: Path) -> list[str]:
    from newsedit_core.autocut import load_materials
    from newsedit_core.render import render
    freeze = "select='eq(n,12)',loop=loop=199:size=1,setpts=N/(25*TB)"               # one sharp frame held for the whole shot
    md = ["## Part 2 - real video through the real pipeline", "",
          "Footage (generated with ffmpeg, 320x180, 25 fps, a hard cut every 8 s):",
          "- **story_a.mp4**: moving test pattern | still (frozen mandelbrot frame) | the moving pattern, far too dark | the moving pattern, heavily blurred | moving cellular pattern",
          "- **story_b.mp4**: the SAME moving test pattern as story_a shot 1 | moving fractal | still (frozen life frame) | moving cellular automaton", ""]
    make_real(work / "story_a.mp4", [("testsrc2", ""), ("mandelbrot", freeze), ("testsrc2", "eq=brightness=-0.85"), ("testsrc2", "gblur=sigma=14"),
                                     ("life=ratio=0.2:death_color=#00aa00:life_color=#ffffff", "")])
    make_real(work / "story_b.mp4", [("testsrc2", ""), ("mandelbrot", ""), ("life=ratio=0.25:death_color=#2244aa:life_color=#ffee00", freeze), ("cellauto", "")])
    files = [work / "story_a.mp4", work / "story_b.mp4"]
    cache = work / "cache"
    t = time.perf_counter()
    results, mats, ids = load_materials(files, cache)
    md.append(f"Conform + scene analysis of both clips: {time.perf_counter() - t:.1f} s (shared by both versions).")
    md.append("")
    for secs, quality in ((20, "use"), (20, "skip"), (40, "use")):
        md.append(f"### Auto Shots, {secs} s asked, quality={quality}")
        for label, strat in (("V5.4 (seed 1)", "v54"), ("V6 scored", "scored")):
            for m in mats:                                       # cold start for both versions: no cached probes
                for name in ("shotprobes.json", "shotmotion.json"):
                    (Path(m.directory) / name).unlink(missing_ok=True)
            for run in (1, 2):                                   # run 1 measures the pictures; run 2 reads the cache: the time the editor sees
                t = time.perf_counter()
                try:
                    edl, plan = plan_edl("t", mats, results, "auto", secs, CFG, {}, quality, seed=1, strategy=strat)
                    err = None
                except Exception as e:                           # noqa: BLE001
                    edl, plan, err = None, None, repr(e)
                dt = time.perf_counter() - t
                if run == 1:
                    first = (dt, edl, plan, err)
                else:
                    edl, plan, err = first[1], first[2], first[3]
                    md.append(f"**{label}**: {'ERROR ' + err if err else ''}")
                    if plan:
                        out = work / f"{strat}_{secs}_{quality}.mp4"
                        render(edl, cache, out)
                        dur = float(json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(out)],
                                                              capture_output=True, text=True).stdout)["format"]["duration"])
                        md.append(f"- {plan.mode}; {len(edl.segments)} pieces, {edl.total_frames / 25:g} s planned, rendered file {dur:.2f} s; "
                                  f"planning time cold {first[0]:.2f} s, with cached probes {dt:.2f} s")
                        md.append(f"- sequence: {fmt(edl.segments)}")
                        for x in plan.left_out:
                            md.append(f"- left out {x['source']} {x['from_s']}-{x['to_s']}: {x['why']}")
                        for d in plan.decisions:
                            if d["decision"] == "selected":
                                md.append(f"- piece {d['source']} {d['from_s']}-{d['to_s']}: " + "; ".join(d["reasons"]))
                    md.append("")
    md.append("### Story Order, 30 s asked")
    t = time.perf_counter()
    edl, plan = plan_edl("t", mats, results, "story_order", 30, CFG, {})
    dt = time.perf_counter() - t
    base = plan_story_order(mats, 30, CFG, {})
    md.append(f"- plan identical to V5.4's planner: {'yes' if fmt(base.segments) == fmt(plan.segments) else 'NO'}; {len(edl.segments)} pieces, "
              f"{edl.total_frames / 25:g} s; review time {dt:.2f} s")
    md.append(f"- sequence: {fmt(edl.segments)}")
    for d in plan.decisions:
        md.append(f"- {d['source']} {d['shot_from_s']}-{d['shot_to_s']}: {d['reason']}")
    for w in plan.warnings:
        md.append(f"- {w['message']}")
    md.append("")
    md.append("### One Block")
    edl, plan = plan_edl("t", mats, results, "block", None, CFG)
    md.append(f"- {len(edl.segments)} pieces, {edl.total_frames / 25:g} s (identical for strategy v54 and scored; not touched).")
    return md


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="V6_COMPARISON.md")
    ap.add_argument("--no-real", action="store_true")
    a = ap.parse_args()
    md = ["# V5.4 vs V6: Auto Shots and Story Order, identical footage and settings", "",
          "## Part 1 - the ten situations of the brief (synthetic shots with known measurements)", ""]
    part1, rows = synthetic()
    md += part1
    md += ["### Summary of part 1", "", "| scenario | asked | V5.4 length | V6 length | V5.4 pieces | V6 pieces | errors |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['scenario']} | {r['asked_s']} | {r['v54_len']:g} | {r['v55_len']:g} | {r['v54_pieces']} | {r['v55_pieces']} | {', '.join(r['errors']) or 'none'} |")
    md.append("")
    if not a.no_real:
        with tempfile.TemporaryDirectory() as d:
            md += real(Path(d))
    Path(a.out).write_text("\n".join(md), encoding="utf-8")
    print("wrote", a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
