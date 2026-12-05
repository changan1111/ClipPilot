import argparse
import json
import sys
import time
from pathlib import Path

from dataclasses import replace
from . import (AnalyzeError, DeliverError, JobError, ConformError, ProbeError, SyncError, ToolError, XDCAMError, FCPXMLError, analyze, conform,
               fingerprint, probe, sync_clips, conform_for_audio, sync_review)
from .plan import EDL, PlanError, invert_ranges, parse_keep_ranges
from .render import RenderError, master_frames, render
from .timebase import FrameRate
from .config import ProjectConfig
from .conform import _json_default


def _progress_printer():
    last = {}

    def show(stage, done, total):
        pct = int(100 * done / total) if total else 100
        if last.get(stage) != pct // 10:
            last[stage] = pct // 10
            print(f"  {stage}: {pct}%", file=sys.stderr)
    return show


def main(argv=None) -> int:
    args_list = sys.argv[1:] if argv is None else list(argv)
    if args_list and args_list[0] == "learn":                  # V7.2: has its own sub-commands (scan, report)
        from .learn import main as learn_main
        return learn_main(args_list[1:])
    ap = argparse.ArgumentParser(prog="newsedit_core")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe", help="show what a file really is")
    p.add_argument("file")
    f = sub.add_parser("fingerprint", help="print the content fingerprint")
    f.add_argument("file")
    f.add_argument("--full", action="store_true", help="hash the whole file")
    c = sub.add_parser("conform", help="convert to the house format and cache it")
    c.add_argument("file")
    c.add_argument("--cache", default="./cache")
    n = sub.add_parser("analyze", help="conform, then find scene cuts, black and silence")
    n.add_argument("file")
    n.add_argument("--cache", default="./cache")
    y = sub.add_parser("sync", help="measure how far the target audio is behind the reference")
    y.add_argument("reference")
    y.add_argument("target")
    y.add_argument("--cache", default="./cache")
    y.add_argument("--max-lag", type=float, default=30.0, help="seconds to search either way")
    y.add_argument("--review", metavar="FILE", help="also write the sync review data (candidates, waveform overviews) as JSON")
    pl = sub.add_parser("plan", help="make an edit list from one clip and the parts to keep or cut")
    pl.add_argument("file")
    pl.add_argument("--keep", help='ranges to keep, e.g. "00:00:02:00-00:00:09:12, 15s-20s"')
    pl.add_argument("--cut", help="ranges to remove instead (same format)")
    pl.add_argument("--out", default="edl.json")
    pl.add_argument("--title", default="Programme")
    pl.add_argument("--cache", default="./cache")
    ac = sub.add_parser("autocut", help="automatic cut (auto shots / one block / story order) of one or more clips into an edit list")
    ac.add_argument("files", nargs="+")
    ac.add_argument("--mode", choices=["auto", "block", "story_order"], default="auto")
    ac.add_argument("--dur", help="length to cut to: 50, 50s, 1:30 (not used by --mode block)")
    ac.add_argument("--buffer", action="store_true", help="add the buffer seconds (10 s) to the length")
    ac.add_argument("--keep", action="append", default=[], metavar="CLIP=RANGES",
                    help='protect ranges of a clip, placed whole: "name=00:00:10:00-00:00:25:00" (repeatable; name = file name without extension)')
    ac.add_argument("--quality", choices=["use", "skip"], default="use", help="auto shots: skip dark/blown/blurred shots when there is enough good material")
    ac.add_argument("--seed", type=int, default=None, help="auto shots, strategy v54 only: same seed, same cut (the scored strategy needs no seed: it is always the same)")
    ac.add_argument("--story-text", default="", help="auto shots (scored): the story's subject in words; footage whose clip note (or transcript text) mentions it is preferred")
    ac.add_argument("--story-file", help="auto shots (scored): the story text from a file")
    ac.add_argument("--note", action="append", default=[], metavar="CLIP=TEXT",
                    help='what is in a clip, in your words: "harbour=fire at the harbour, firefighters" (repeatable; file names are never used as evidence)')
    ac.add_argument("--strategy", choices=["scored", "v54"], default="scored",
                    help="auto shots: scored = V6 measured score, deterministic, every piece explained; v54 = the original planner (seeded shuffle)")
    ac.add_argument("--statement", metavar="CLIP=IN-OUT", help="auto shots: the key statement (one range, placed after a picture opener, ending on a sentence end)")
    ac.add_argument("--statement-ends", default="", help="sentence ends of the statement in seconds in the clip, comma separated (brief prints them)")
    ac.add_argument("--accept-over", action="store_true", help="take the longer sentence end offered when the statement would run past the length asked")
    ac.add_argument("--out", default="edl.json")
    ac.add_argument("--title", default="Programme")
    ac.add_argument("--cache", default="./cache")
    br = sub.add_parser("brief", help="read what is said in a clip and propose the key statement and a summary (a person confirms)")
    br.add_argument("clip")
    br.add_argument("--story", default="", help="one line: what viewers must take away")
    sub.add_parser("learn", help="learn the editing style from finished videos: learn scan FOLDER, then learn report FOLDER", add_help=False)
    iv = sub.add_parser("interview", help="several camera clips: sync, cut by audio-follow or a pattern, into an edit list")
    iv.add_argument("files", nargs="+", help="camera clips; the first is the reference camera")
    iv.add_argument("--recorder", help="a separate sound clip to use as the sound")
    iv.add_argument("--wide", type=int, default=1, help="which camera (1, 2, ...) is the wide shot")
    iv.add_argument("--pattern", default="", help='for example "1:6, W:4, 2:5"; empty = follow the loudest mic')
    iv.add_argument("--insync", action="store_true", help="the cameras started together: skip the audio match")
    iv.add_argument("--accept-sync", action="store_true", help="cut even if a camera's audio cannot be matched")
    iv.add_argument("--dur", help="length to cut to (default: everything the cameras and sound cover)")
    iv.add_argument("--wide-every", type=float, default=0.0, metavar="SECONDS", help="audio-follow: cut to the wide camera after this many seconds of close shots (V3 used 20; 0 = off)")
    iv.add_argument("--wide-len", type=float, default=4.0, metavar="SECONDS", help="length of that wide shot (V3 used 4)")
    iv.add_argument("--out", default="edl.json")
    iv.add_argument("--title", default="Interview")
    iv.add_argument("--cache", default="./cache")
    rd = sub.add_parser("render", help="render an edit list to a finished file")
    rd.add_argument("edl")
    rd.add_argument("output")
    rd.add_argument("--cache", default="./cache")
    rd.add_argument("--workers", type=int, default=None)
    rd.add_argument("--smart", action="store_true",
                    help="copy untouched whole GOPs instead of re-encoding them (falls back to a full render if unsafe)")
    vf = sub.add_parser("verify", help="check a finished file: decode, length, black, silence, loudness, clipping")
    vf.add_argument("file")
    vf.add_argument("--edl", help="edit list, to check the length against the plan")
    dl = sub.add_parser("deliver", help="verify, then put the file into the playout folder atomically")
    dl.add_argument("file")
    dl.add_argument("dest", help="playout folder (must already exist)")
    dl.add_argument("--staging", help="local folder to keep verified files in if the destination is down")
    dl.add_argument("--edl")
    dl.add_argument("--name", help="file name in the destination (default: same name)")
    dl.add_argument("--overwrite", action="store_true", help="replace a different file with the same name")
    fl = sub.add_parser("flush", help="deliver files waiting in the staging folder")
    fl.add_argument("--staging", required=True)
    pd = sub.add_parser("pending", help="list files waiting to be delivered")
    pd.add_argument("--staging", required=True)
    fx = sub.add_parser("fcpxml", help="export an edit list as a Final Cut Pro X project (FCPXML 1.10)")
    fx.add_argument("edl")
    fx.add_argument("out")
    fx.add_argument("--event", help="event name (default: the edit list title)")
    fx.add_argument("--interlaced", action="store_true", help="make the timeline 1080i (25i, top field first) instead of progressive")
    fx.add_argument("--project", help="project name (default: the edit list title)")
    fx.add_argument("--original-layer", action="store_true", help="put the untouched original under EVERY edited piece (own lane, same moment, sound muted) and number the pieces")
    xd = sub.add_parser("xdcam", help="encode a finished programme to XDCAM HD422 50 Mbps 1080i25 (MXF, PCM 48 kHz)")
    xd.add_argument("file", help="finished programme (25 fps, from render)")
    xd.add_argument("out", help="output file, must end in .mxf")
    for q in (vf, dl):
        q.add_argument("--xdcam", action="store_true", help="the file must also match the XDCAM HD422 broadcast spec")
        q.add_argument("--target-lufs", type=float, default=None)
        q.add_argument("--tolerance", type=float, default=None, help="LU either side of the target")
        q.add_argument("--max-true-peak", type=float, default=None)
        q.add_argument("--loudness-warn-only", action="store_true")
    pf = sub.add_parser("preflight", help="check this machine is ready (ffmpeg, folders, disk, database, clock)")
    pf.add_argument("--cache")
    pf.add_argument("--staging")
    pf.add_argument("--dest", help="playout folder (must exist)")
    pf.add_argument("--work")
    pf.add_argument("--db")
    pf.add_argument("--min-free-gb", type=float, default=5.0)
    pf.add_argument("--ntp", help="time server to compare the clock with, e.g. pool.ntp.org")
    sb = sub.add_parser("submit", help="add a job to the queue")
    sb.add_argument("kind", choices=["programme", "render", "verify", "deliver"])
    sb.add_argument("--db", default="./newsedit.db")
    sb.add_argument("--edl")
    sb.add_argument("--out")
    sb.add_argument("--cache", default="./cache")
    sb.add_argument("--file")
    sb.add_argument("--dest")
    sb.add_argument("--staging")
    sb.add_argument("--name")
    sb.add_argument("--priority", type=int, default=0)
    sb.add_argument("--xdcam", action="store_true", help="deliver (or check) XDCAM HD422 MXF instead of mp4")
    jb = sub.add_parser("jobs", help="look at or cancel jobs")
    jb.add_argument("action", choices=["list", "show", "cancel", "health"])
    jb.add_argument("id", nargs="?", type=int)
    jb.add_argument("--db", default="./newsedit.db")
    jb.add_argument("--state")
    wk = sub.add_parser("worker", help="run the job queue (one per database)")
    wk.add_argument("--db", default="./newsedit.db")
    wk.add_argument("--workers", type=int, default=1)
    wk.add_argument("--work", default="./work", help="folder for unfinished render pieces")
    wk.add_argument("--once", action="store_true", help="exit when the queue is empty")
    wk.add_argument("--log", help="write JSON log lines to this file")
    wk.add_argument("--retry-delay", type=float, default=30.0)
    wk.add_argument("--flush-interval", type=float, default=60.0)
    sv = sub.add_parser("serve", help="run the web UI and API together with the job runner")
    sv.add_argument("--config", default="newsedit.web.json", help="JSON settings file (default newsedit.web.json; make one with `init`)")
    sv.add_argument("--https", action="store_true", help="serve HTTPS with a self-signed certificate (made once in cert_dir)")
    sv.add_argument("--no-browser", action="store_true", help="do not open the browser (it opens on this machine for a localhost server)")
    ini = sub.add_parser("init", help="write a ready-to-run settings file for a Mac (one editor, or --network for the newsroom)")
    ini.add_argument("--config", default="newsedit.web.json")
    ini.add_argument("--network", action="store_true", help="0.0.0.0 with HTTPS and sign-in instead of one editor on this Mac")
    ini.add_argument("--force", action="store_true")
    dr = sub.add_parser("doctor", help="check this machine and the settings file; says what to fix")
    dr.add_argument("--config", help="settings file to check as well")
    dr.add_argument("--ntp", help="time server to compare the clock with")
    us = sub.add_parser("users", help="local sign-ins: list, add, passwd, remove, disable, enable, revoke, unrevoke, offline-list, offline-clear")
    us.add_argument("action", choices=["list", "add", "passwd", "remove", "disable", "enable", "revoke", "unrevoke", "offline-list", "offline-clear"])
    us.add_argument("name", nargs="?")
    us.add_argument("--role", choices=["editor", "admin"], default="editor")
    us.add_argument("--password", help="for scripts only: it stays in your shell history, so normally leave it out and type it when asked")
    us.add_argument("--config", help="settings file (the sign-ins live in its database); default newsedit.web.json if present")
    us.add_argument("--db", help="database file (instead of --config)")
    au = sub.add_parser("auth", help="password hash for the break-glass admin, and the audit log")
    au.add_argument("action", choices=["hash-password", "audit"])
    au.add_argument("--db", default="./newsedit.db")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "probe":
            print(json.dumps(probe(a.file), indent=2, default=_json_default))
        elif a.cmd == "fingerprint":
            print(fingerprint(a.file, full=a.full))
        elif a.cmd == "analyze":
            print(json.dumps(analyze(conform(a.file, a.cache)), indent=2))
        elif a.cmd == "sync":
            ref, tgt = conform_for_audio(a.reference, a.cache), conform_for_audio(a.target, a.cache)
            res = sync_clips(ref, tgt, a.max_lag)
            if a.review:
                Path(a.review).write_text(json.dumps(sync_review(ref, tgt, max_lag_s=a.max_lag)))
            out = {**res.__dict__, "needs_review": res.needs_review}
            if out["ratio"] == float("inf"):
                out["ratio"] = None          # no competing peak at all
            print(json.dumps(out, indent=2, default=lambda o: o.__dict__))
        elif a.cmd == "plan":
            if bool(a.keep) == bool(a.cut):
                raise PlanError("give exactly one of --keep or --cut")
            cfg = ProjectConfig()
            fr = FrameRate(cfg.fps)
            res = conform(a.file, a.cache, cfg)
            total = master_frames(res.conformed, fr)
            ranges = parse_keep_ranges(a.keep or a.cut, fr)
            if a.cut:
                ranges = invert_ranges(ranges, total)
            edl = EDL(a.title, cfg.fps)
            edl.add_source("A", res)
            edl.add_ranges("A", ranges, total_frames=total)
            edl.save(a.out)
            print(f"saved {a.out}: {len(edl.segments)} segment(s), {edl.total_frames} frames "
                  f"({fr.format_timecode(edl.total_frames)})")
        elif a.cmd == "brief":
            from .brief import main as brief_main
            return brief_main([a.clip] + (["--story", a.story] if a.story else []))
        elif a.cmd == "autocut":
            from .autocut import CutConfig, MODE_LABELS, keeps_from_items, load_materials, parse_duration, plan_edl
            cfg = ProjectConfig()
            ccfg = CutConfig()
            secs = parse_duration(a.dur) if a.dur else None
            if a.mode != "block":
                if not secs or secs <= 0:
                    raise PlanError("give the length to cut to with --dur (for example 50 or 1:30)")
                if a.buffer:
                    secs += ccfg.buffer_seconds
            fr = FrameRate(cfg.fps)
            results, mats, ids = load_materials(a.files, a.cache, cfg)
            keeps = keeps_from_items(a.keep, ids, fr)
            relevance = None
            story_text = (Path(a.story_file).read_text(encoding="utf-8") if a.story_file else a.story_text).strip()
            if story_text and a.mode == "auto":
                from .editorial import Relevance, notes_from_items
                relevance = Relevance(story_text, notes_from_items(a.note, ids))
            statement = None
            if a.statement and a.mode == "auto":
                from .autocut import statement_from_item
                ends = [float(x) for x in a.statement_ends.replace(",", " ").split()]
                statement = statement_from_item(a.statement, ids, fr, ends)
            edl, plan = plan_edl(a.title, mats, results, a.mode, secs, ccfg, keeps, a.quality, seed=a.seed, strategy=a.strategy, relevance=relevance,
                                 statement=statement, accept_over=a.accept_over)
            for w in plan.warnings if statement is not None else []:
                print("note:", w, file=sys.stderr)
            edl.save(a.out)
            st = plan.stats
            print(f"saved {a.out}: {MODE_LABELS.get(plan.mode, plan.mode)}; {len(edl.segments)} segment(s), "
                  f"{edl.total_frames} frames ({fr.format_timecode(edl.total_frames)})"
                  + (f"; {st.get('dup', 0)} duplicate and {st.get('bad', 0)} flagged shot(s)" if a.mode == "auto" else ""))
            try:                                                # why each piece is there, for anyone who wants to challenge it
                from .cutaudit import audit_cut
                log, checks, notes = audit_cut(mats, edl.segments, mode=a.mode, plan_mode=plan.mode, cfg=ccfg, requested_seconds=secs,
                                               keeps=keeps, left_out=plan.left_out, decisions=plan.decisions)
                log_path = str(a.out) + ".decisions.json"
                Path(log_path).write_text(json.dumps({"checks": checks, "pieces": log, "left_out": plan.left_out, "strategy": plan.stats.get("strategy"),
                                                       "editorial": plan.decisions, "warnings": plan.warnings}, indent=2),
                                          encoding="utf-8")
                print(f"decision log: {log_path}")
                for note in notes:
                    print(f"note: {note}", file=sys.stderr)
                for w in plan.warnings:
                    print(f"note: {w['message']}", file=sys.stderr)
                if relevance is not None and plan.stats.get("relevance"):
                    print(f"note: story relevance {plan.stats['relevance']}", file=sys.stderr)
                if plan.stats.get("strategy_fallback"):
                    print(f"note: the scored strategy failed and V5.4's planner was used ({plan.stats['strategy_fallback']})", file=sys.stderr)
            except Exception as e:                              # noqa: BLE001
                print(f"note: the check of the pieces could not be made ({e})", file=sys.stderr)
            if a.mode != "block" and abs(edl.total_frames - float(secs * cfg.fps)) > float(cfg.fps):
                print(f"note: asked for {secs} s, the plan is {float(fr.frames_to_seconds(edl.total_frames)):.1f} s "
                      "(V3 keeps its shot minimum even when that runs over or short)", file=sys.stderr)
        elif a.cmd == "interview":
            from .autocut import parse_duration
            from .interview import plan_interview
            secs = parse_duration(a.dur) if a.dur else None
            edl, info = plan_interview(a.title, a.files, a.cache, ProjectConfig(), recorder=a.recorder, wide=a.wide - 1,
                                       pattern=a.pattern, insync=a.insync, accept_sync=a.accept_sync, seconds=secs,
                                       wide_every=a.wide_every, wide_len=a.wide_len)
            edl.save(a.out)
            fr = FrameRate(ProjectConfig().fps)
            print(f"saved {a.out}: interview by {info['mode']}; {len(edl.segments)} segment(s), {edl.total_frames} frames "
                  f"({fr.format_timecode(edl.total_frames)})")
            for cam, ms in info["offsets_ms"].items():
                print(f"  {cam}: {ms:+.1f} ms against the reference camera")
            for w in info["weak"]:
                print(f"warning: the audio of {w} could not be matched; it was cut as if it started with the reference", file=sys.stderr)
            for note in info["notes"]:
                print(f"note: {note}", file=sys.stderr)
            if info.get("decisions"):                           # why each shot is on screen, for anyone who wants to challenge it
                import json as _json
                log_path = str(a.out) + ".decisions.json"
                Path(log_path).write_text(_json.dumps({"checks": info.get("checks"), "shots": info["decisions"]}, indent=2),
                                          encoding="utf-8")
                print(f"decision log: {log_path}")
        elif a.cmd in ("verify", "deliver"):
            from .config import DeliveryProfile, VerifyProfile, XDCAMProfile
            from .verify import verify as run_verify
            rules = VerifyProfile()
            if a.target_lufs is not None:
                rules = replace(rules, target_lufs=a.target_lufs)
            if a.tolerance is not None:
                rules = replace(rules, loudness_tolerance=a.tolerance)
            if a.max_true_peak is not None:
                rules = replace(rules, max_true_peak_db=a.max_true_peak)
            if a.loudness_warn_only:
                rules = replace(rules, loudness_severity="warn")
            frames = EDL.load(a.edl).total_frames if a.edl else None
            if a.cmd == "verify":
                res = run_verify(a.file, frames, rules=rules, xdcam=XDCAMProfile() if a.xdcam else None)
                print(res.report(a.file))
                return 0 if res.passed else 1
            from .deliver import VerificationFailed, deliver
            show = _progress_printer()
            try:
                d = deliver(a.file, a.dest, a.name, a.staging, frames, rules=rules,
                            delivery=DeliveryProfile(overwrite=a.overwrite), progress=show,
                            xdcam=XDCAMProfile() if a.xdcam else None)
            except VerificationFailed as e:
                print(e.result.report(a.file))
                print(f"error: {e}", file=sys.stderr)
                return 1
            print(f"{d.state}: {d.message}")
            return 0 if d.delivered else 3
        elif a.cmd == "xdcam":
            from .xdcam import to_xdcam
            r = to_xdcam(a.file, a.out)
            print(f"wrote {r.path}: {r.frames} frames, XDCAM HD422 50 Mbps 1080i25 (run verify --xdcam before delivery)")
        elif a.cmd == "fcpxml":
            from .fcpxml import export_fcpxml
            r = export_fcpxml(EDL.load(a.edl), a.out, event=a.event, project=a.project,
                              field_order="upper first" if a.interlaced else None,
                              ref_layer=bool(a.original_layer), number_pieces=bool(a.original_layer))
            print(f"wrote {r.path}: {r.segments} segment(s), {r.audio_clips} connected sound clip(s), {r.frames} frames")
            for w in r.warnings:
                print(f"warning: {w}", file=sys.stderr)
        elif a.cmd == "flush":
            from .deliver import flush
            results = flush(a.staging, progress=_progress_printer())
            for d in results:
                print(f"{d.state}: {d.name}: {d.message}")
            print(f"{sum(d.delivered for d in results)} delivered, {sum(not d.delivered for d in results)} still waiting")
            return 0 if all(d.delivered for d in results) else 3
        elif a.cmd == "pending":
            from .deliver import pending
            items = pending(a.staging)
            for p in items:
                print(f"{p.created}  {p.name}  ->  {p.destination}  ({p.size} bytes)"
                      + (f"  last error: {p.last_error}" if p.last_error else ""))
            print(f"{len(items)} waiting to deliver")
        elif a.cmd == "preflight":
            from .preflight import ok, preflight as run_pf, report
            checks = run_pf(a.cache, a.staging, a.dest, a.work, a.db, a.min_free_gb, a.ntp)
            print(report(checks))
            return 0 if ok(checks) else 1
        elif a.cmd == "submit":
            from .jobs import JobStore
            need = {"programme": ("edl", "out", "dest"), "render": ("edl", "out"), "verify": ("file",),
                    "deliver": ("file", "dest")}[a.kind]
            missing = [f"--{n}" for n in need if not getattr(a, n)]
            if missing:
                raise PlanError(f"{a.kind} needs {', '.join(missing)}")
            keys = ("edl", "out", "cache", "file", "dest", "staging", "name")
            payload = {k: str(Path(getattr(a, k)).resolve()) if k in ("edl", "out", "cache", "file", "dest", "staging")
                       and getattr(a, k) else getattr(a, k) for k in keys if getattr(a, k)}
            if a.xdcam:
                payload["xdcam"] = True
            print(JobStore(a.db).submit(a.kind, payload, a.priority))
        elif a.cmd == "jobs":
            from .jobs import JobStore
            st = JobStore(a.db)
            if a.action == "list":
                for j in st.list(a.state):
                    print(f"{j['id']:>5}  {j['state']:<9} {j['kind']:<9} try {j['attempts']}/{j['max_attempts']}  "
                          f"{j['progress'] or ''}  {j['error'] or ''}")
            elif a.action == "health":
                print(json.dumps(st.stats(), indent=2))
            elif a.id is None:
                raise JobError("give a job id")
            elif a.action == "cancel":
                print(st.request_cancel(a.id))
            else:
                j = st.get(a.id)
                if j is None:
                    raise JobError(f"no job {a.id}")
                print(json.dumps(j, indent=2, default=str))
                for e in st.events(a.id):
                    print(f"  {time.strftime('%H:%M:%S', time.localtime(e['ts']))}  {e['event']}  {e['detail'] or ''}")
        elif a.cmd == "worker":
            from .jobs import InstanceLock, JobStore, Runner, RunnerConfig, setup_logging
            setup_logging(a.log)
            with InstanceLock(a.db + ".lock"):
                r = Runner(JobStore(a.db), RunnerConfig(workers=a.workers, work_root=a.work,
                                                         retry_delay=a.retry_delay, flush_interval=a.flush_interval)).start()
                try:
                    if a.once:
                        r.run_until_idle()
                    else:
                        while True:
                            time.sleep(1)
                except KeyboardInterrupt:
                    print("stopping; running jobs will resume next time", file=sys.stderr)
                finally:
                    r.stop()
        elif a.cmd == "serve":
            from .jobs import setup_logging
            from .web import LOOPBACK, WebConfig, serve
            setup_logging()
            if not Path(a.config).is_file():
                print(f"error: {a.config} not found. Make one with:  python -m newsedit_core init", file=sys.stderr)
                return 1
            cfg = WebConfig.from_file(a.config)
            if a.https:
                cfg.https = True
            if not a.no_browser and cfg.host in LOOPBACK:
                import threading
                import webbrowser
                threading.Timer(1.2, lambda: webbrowser.open(f"{'https' if cfg.https else 'http'}://127.0.0.1:{cfg.port}")).start()
            serve(cfg)
        elif a.cmd == "init":
            from .init import write_settings
            path, notes = write_settings(a.config, network=a.network, force=a.force)
            print(f"wrote {path} ({'network: HTTPS, sign-in required' if a.network else 'one editor on this Mac: no sign-in'})")
            for n in notes:
                print(f"note: {n}")
            print("next:  python -m newsedit_core doctor --config " + str(path) + ("\n       python -m newsedit_core users add NAME   (network mode needs a login)" if a.network else ""))
        elif a.cmd == "doctor":
            from .doctor import run_doctor
            from .web import WebConfig
            cfg = None
            if a.config:
                if not Path(a.config).is_file():
                    print(f"error: {a.config} not found", file=sys.stderr)
                    return 1
                cfg = WebConfig.from_file(a.config)
            return run_doctor(cfg, a.ntp)
        elif a.cmd == "users":
            return _users(a)
        elif a.cmd == "auth":
            from .auth import Auth, hash_password
            if a.action == "hash-password":
                import getpass
                pw = getpass.getpass("Break-glass password: ")
                if pw != getpass.getpass("Again: "):
                    raise JobError("passwords differ")
                print(hash_password(pw))
            else:
                for e in reversed(Auth(a.db).audit_log(500)):
                    print(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(e['ts']))}  {e['user'] or '-':<28} {e['action']:<16} {e['detail'] or ''}  [{e['ip'] or ''}]")
        elif a.cmd == "render":
            from .config import RenderProfile
            edl = EDL.load(a.edl)
            last = {}
            def show(stage, done, total):
                if last.get(stage) != done:
                    last[stage] = done
                    print(f"  {stage}: {done}/{total}", file=sys.stderr)
            res = render(edl, a.cache, a.output, profile=RenderProfile(workers=a.workers, smart=a.smart), progress=show)
            print(f"rendered {res.output} ({res.actual_frames} frames, {res.seconds:.1f}s); report: {res.report_path}")
            if a.smart:
                print(f"smart render: {res.copied_frames} of {res.planned_frames} frames copied" if res.copied_frames
                      else f"smart render {res.smart_note}")
        else:
            r = conform(a.file, a.cache)
            print(("cache hit: " if r.cache_hit else "conformed: ") + str(r.directory))
    except (ProbeError, ConformError, ToolError, AnalyzeError, SyncError, PlanError, RenderError, DeliverError, JobError, XDCAMError, FCPXMLError, ValueError, FileExistsError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


def _users(a) -> int:
    """V3's manage_users.py, on the job database. Passwords are asked for, never echoed."""
    import getpass
    from .auth import Auth, AuthError
    from .web import WebConfig
    db = a.db
    if not db:
        cfgp = a.config or ("newsedit.web.json" if Path("newsedit.web.json").is_file() else None)
        db = WebConfig.from_file(cfgp).db if cfgp else "./newsedit.db"
    Path(db).parent.mkdir(parents=True, exist_ok=True)
    auth = Auth(db)
    need = a.action in ("add", "passwd", "remove", "disable", "enable", "revoke", "unrevoke") and not a.name
    if need:
        print(f"error: {a.action} needs a NAME", file=sys.stderr)
        return 1

    def ask() -> str:
        if a.password:
            return a.password
        pw = getpass.getpass("Password (8+ characters): ")
        if pw != getpass.getpass("Repeat password: "):
            raise AuthError("the two passwords do not match", 400)
        return pw
    try:
        if a.action == "list":
            rows = auth.accounts()
            for r in rows:
                flags = [r["role"]] + (["disabled"] if r["disabled"] else []) + (["REVOKED"] if r["revoked"] else [])
                print(f"  {r['name']:<28} {' '.join(flags)}")
            other = sorted(auth.revoked() - {r["name"] for r in rows})
            if other:
                print("Revoked (other logins): " + ", ".join(other))
            if not rows and not other:
                print("No local accounts.")
        elif a.action == "add":
            print(f"Account '{auth.account_add(a.name, ask(), a.role)}' saved ({a.role}).")
        elif a.action == "passwd":
            if auth.norm(a.name) not in {r["name"] for r in auth.accounts()}:
                print("No such local account.", file=sys.stderr)
                return 1
            role = next(r["role"] for r in auth.accounts() if r["name"] == auth.norm(a.name))
            auth.account_add(a.name, ask(), role)
            print("Password changed. Their open sessions were ended.")
        elif a.action == "remove":
            print("Removed." if auth.account_remove(a.name) else "Not found.")
        elif a.action in ("disable", "enable"):
            print("Done." if auth.account_set_disabled(a.name, a.action == "disable") else "Not found.")
        elif a.action in ("revoke", "unrevoke"):
            auth.revoke(a.name, a.action == "revoke")
            print(f"{auth.norm(a.name)}: {a.action}d. A running console applies this on that person's next request.")
        elif a.action == "offline-list":
            rows = auth.cache_list()
            for r in rows:
                print(f"  {r['name']:<32} cached {time.strftime('%d %b %Y %H:%M', time.localtime(r['cached_at']))}")
            if not rows:
                print("No offline logins cached.")
        elif a.action == "offline-clear":
            print(f"Cleared {auth.cache_clear(a.name)} offline login(s).")
    except AuthError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
