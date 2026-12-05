"""Job queue, journal and runner. Everything is kept in SQLite (WAL), so it survives restarts.

States: queued -> running -> done | waiting (verified, staged, destination down) | failed | cancelled.
A crash or restart puts running jobs back in the queue; finished steps are not repeated, and a render
re-encodes only the video pieces that were not finished. Steps and errors go in a journal table.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass, field, fields
from pathlib import Path

from .config import DeliveryProfile, RenderProfile, VerifyProfile, XDCAMProfile
from .deliver import DeliverError, VerificationFailed, deliver, flush
from .config import ProjectConfig
from .audioclip import conform_for_audio
from .conform import conform
from .plan import EDL, PlanError, invert_ranges, parse_keep_ranges
from .proc import Cancelled
from .render import master_frames, render
from .sync import SyncError
from .syncreview import lag_to_shift_samples, review
from .timebase import FrameRate
from .verify import verify
from .xdcam import to_xdcam

log = logging.getLogger("newsedit")

QUEUED, RUNNING, DONE, WAITING, FAILED, CANCELLED = "queued", "running", "done", "waiting", "failed", "cancelled"
ACTIVE = (QUEUED, RUNNING)


class JobError(RuntimeError):
    pass


class NonRetryable(JobError):
    """A failure that trying again cannot fix."""


# --- logging ---------------------------------------------------------------------

class JsonFormatter(logging.Formatter):
    def format(self, r: logging.LogRecord) -> str:
        d = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(r.created)), "level": r.levelname,
             "msg": r.getMessage(), **getattr(r, "fields", {})}
        if r.exc_info:
            d["exc"] = self.formatException(r.exc_info)
        return json.dumps(d, default=str)


def setup_logging(path=None, level=logging.INFO) -> None:
    """One JSON object per line, to a file or to stderr."""
    h = logging.FileHandler(path, encoding="utf-8") if path else logging.StreamHandler()
    h.setFormatter(JsonFormatter())
    log.handlers[:] = [h]
    log.setLevel(level)
    log.propagate = False


def _log(msg: str, level=logging.INFO, **fields_) -> None:
    log.log(level, msg, extra={"fields": fields_})


# --- single-instance lock --------------------------------------------------------

class InstanceLock:
    """An OS file lock: released automatically if the process dies, so it is never left stale."""

    def __init__(self, path):
        self.path, self._fh = Path(path), None

    def acquire(self) -> "InstanceLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            raise JobError(f"another instance is already running (lock: {self.path})") from None
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        self._fh = fh
        return self

    def release(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None

    __enter__ = acquire

    def __exit__(self, *a):
        self.release()


# --- the store -------------------------------------------------------------------

SCHEMA = """
create table if not exists jobs(
  id integer primary key autoincrement, kind text not null, payload text not null, state text not null,
  priority integer not null default 0, attempts integer not null default 0, max_attempts integer not null default 3,
  available_at real not null default 0, created real not null, updated real not null, started real, finished real,
  progress text, error text, result text, cancel_requested integer not null default 0);
create index if not exists jobs_state on jobs(state, priority desc, id);
create table if not exists steps(job_id integer not null, name text not null, result text, ts real not null,
  primary key(job_id, name));
create table if not exists journal(id integer primary key autoincrement, job_id integer, ts real not null,
  event text not null, detail text);
create table if not exists planned(name text primary key, frames integer not null, made real not null);
create table if not exists settings(key text primary key, value text not null);
"""


def _decode(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    for k in ("payload", "result"):
        d[k] = json.loads(d[k]) if d.get(k) else None
    return d


class JobStore:
    # planned story lengths (QC compares an export from the editor with them) and editable settings
    def set_planned(self, name: str, frames: int) -> None:
        with self.c:
            self.c.execute("insert into planned(name, frames, made) values(?,?,?) on conflict(name) do update "
                           "set frames=excluded.frames, made=excluded.made", (name, int(frames), time.time()))

    def planned_for(self, filename: str) -> int | None:
        """Planned frames for an exported file: the longest planned name the file name starts with (an editor's export may
        add a suffix to the project name)."""
        stem = Path(filename).stem
        rows = self.c.execute("select name, frames from planned order by length(name) desc").fetchall()
        return next((r["frames"] for r in rows if stem.startswith(r["name"])), None)

    def get_settings(self) -> dict:
        return {r["key"]: json.loads(r["value"]) for r in self.c.execute("select key, value from settings")}

    def set_settings(self, values: dict) -> None:
        with self.c:
            for k, v in values.items():
                self.c.execute("insert into settings(key, value) values(?,?) on conflict(key) do update set value=excluded.value",
                               (k, json.dumps(v)))

    def __init__(self, path):
        self.path = str(path)
        self._local = threading.local()
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.c.executescript(SCHEMA)

    @property
    def c(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            con = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            con.row_factory = sqlite3.Row
            con.execute("pragma journal_mode=wal")
            con.execute("pragma synchronous=full")
            con.execute("pragma busy_timeout=30000")
            self._local.con = con
        return con

    @contextlib.contextmanager
    def tx(self):
        self.c.execute("begin immediate")
        try:
            yield self.c
        except BaseException:
            self.c.execute("rollback")
            raise
        else:
            self.c.execute("commit")

    # jobs
    def submit(self, kind: str, payload: dict, priority: int = 0, max_attempts: int = 3) -> int:
        now = time.time()
        with self.tx() as c:
            cur = c.execute("insert into jobs(kind,payload,state,priority,max_attempts,created,updated) "
                            "values(?,?,?,?,?,?,?)", (kind, json.dumps(payload), QUEUED, priority, max_attempts, now, now))
            self._journal(c, cur.lastrowid, "submitted", kind)
            return cur.lastrowid

    def get(self, job_id: int) -> dict | None:
        return _decode(self.c.execute("select * from jobs where id=?", (job_id,)).fetchone())

    def list(self, state: str | None = None, limit: int = 50) -> list[dict]:
        q, a = "select * from jobs", []
        if state:
            q, a = q + " where state=?", [state]
        rows = self.c.execute(q + " order by id desc limit ?", a + [limit]).fetchall()
        return [_decode(r) for r in rows]

    def claim(self, now: float | None = None) -> dict | None:
        now = now or time.time()
        with self.tx() as c:
            row = c.execute("select * from jobs where state=? and available_at<=? "
                            "order by priority desc, id limit 1", (QUEUED, now)).fetchone()
            if row is None:
                return None
            c.execute("update jobs set state=?, attempts=attempts+1, started=?, updated=?, error=null where id=?",
                      (RUNNING, now, now, row["id"]))
            self._journal(c, row["id"], "started", f"attempt {row['attempts'] + 1}")
        return self.get(row["id"])

    def finish(self, job_id: int, state: str, result: dict | None = None, error: str | None = None) -> None:
        now = time.time()
        with self.tx() as c:
            c.execute("update jobs set state=?, result=?, error=?, updated=?, finished=? where id=?",
                      (state, json.dumps(result) if result is not None else None, error, now, now, job_id))
            self._journal(c, job_id, state, error or "")

    def retry_later(self, job_id: int, delay: float, error: str, count_attempt: bool = True) -> None:
        now = time.time()
        with self.tx() as c:
            c.execute("update jobs set state=?, available_at=?, error=?, updated=?, attempts=attempts-? where id=?",
                      (QUEUED, now + delay, error, now, 0 if count_attempt else 1, job_id))
            self._journal(c, job_id, "retry", f"in {delay:.0f}s: {error}")

    def set_progress(self, job_id: int, text: str) -> None:
        self.c.execute("update jobs set progress=?, updated=? where id=?", (text, time.time(), job_id))

    def request_cancel(self, job_id: int) -> str:
        with self.tx() as c:
            row = c.execute("select state from jobs where id=?", (job_id,)).fetchone()
            if row is None:
                raise JobError(f"no job {job_id}")
            if row["state"] == QUEUED:
                now = time.time()
                c.execute("update jobs set state=?, finished=?, updated=? where id=?", (CANCELLED, now, now, job_id))
                self._journal(c, job_id, "cancelled", "while queued")
                return CANCELLED
            if row["state"] == RUNNING:
                c.execute("update jobs set cancel_requested=1 where id=?", (job_id,))
                self._journal(c, job_id, "cancel requested", "")
                return "cancelling"
            raise JobError(f"job {job_id} is {row['state']} and cannot be cancelled")

    def cancel_requested(self, job_id: int) -> bool:
        r = self.c.execute("select cancel_requested from jobs where id=?", (job_id,)).fetchone()
        return bool(r and r["cancel_requested"])

    # steps
    def step_result(self, job_id: int, name: str):
        r = self.c.execute("select result from steps where job_id=? and name=?", (job_id, name)).fetchone()
        return None if r is None else json.loads(r["result"])

    def step_done(self, job_id: int, name: str, result) -> None:
        with self.tx() as c:
            c.execute("insert or replace into steps(job_id,name,result,ts) values(?,?,?,?)",
                      (job_id, name, json.dumps(result), time.time()))
            self._journal(c, job_id, f"step {name} done", "")

    def step_forget(self, job_id: int, name: str) -> None:
        self.c.execute("delete from steps where job_id=? and name=?", (job_id, name))

    # journal
    @staticmethod
    def _journal(c, job_id, event, detail) -> None:
        c.execute("insert into journal(job_id,ts,event,detail) values(?,?,?,?)", (job_id, time.time(), event, detail))

    def note(self, job_id: int | None, event: str, detail: str = "") -> None:
        with self.tx() as c:
            self._journal(c, job_id, event, detail)

    def events(self, job_id: int) -> list[dict]:
        return [dict(r) for r in self.c.execute("select ts,event,detail from journal where job_id=? order by id", (job_id,))]

    # restart and health
    def recover(self) -> int:
        """After a restart nothing is really running. Put those jobs back, unless they keep crashing."""
        n, now = 0, time.time()
        with self.tx() as c:
            for r in c.execute("select id,attempts,max_attempts from jobs where state=?", (RUNNING,)).fetchall():
                if r["attempts"] >= r["max_attempts"]:
                    c.execute("update jobs set state=?, error=?, finished=?, updated=? where id=?",
                              (FAILED, "gave up: the process stopped while this job ran, too many times", now, now, r["id"]))
                    self._journal(c, r["id"], "failed", "crash loop")
                else:
                    c.execute("update jobs set state=?, updated=? where id=?", (QUEUED, now, r["id"]))
                    self._journal(c, r["id"], "recovered", "put back in the queue after a restart")
                n += 1
        return n

    def stats(self) -> dict:
        counts = {s: 0 for s in (QUEUED, RUNNING, DONE, WAITING, FAILED, CANCELLED)}
        for r in self.c.execute("select state, count(*) n from jobs group by state"):
            counts[r["state"]] = r["n"]
        old = self.c.execute("select min(created) m from jobs where state=?", (QUEUED,)).fetchone()["m"]
        return {"counts": counts, "oldest_queued_seconds": round(time.time() - old, 1) if old else 0}


# --- running jobs ----------------------------------------------------------------

@dataclass
class RunnerConfig:
    workers: int = 1
    tokens: dict = field(default_factory=lambda: {"cpu": 1, "net": 2})   # how many jobs may use each resource at once
    poll: float = 0.5
    retry_delay: float = 30.0            # seconds before a failed attempt is tried again (doubles each time)
    min_free_bytes: int = 2 * 1024 ** 3  # refuse to start a render with less free space than this
    flush_interval: float = 60.0         # how often waiting deliveries are retried
    work_root: str = "./work"


class JobContext:
    def __init__(self, runner: "Runner", job: dict):
        self.runner, self.job, self.store = runner, job, runner.store
        self.cancel = threading.Event()
        self.shutdown = False
        self._cleanups: list = []
        self._last = (None, 0.0)

    def progress(self, stage: str, done: int, total: int) -> None:
        now = time.monotonic()
        if stage != self._last[0] or done >= total or now - self._last[1] > 1.0:
            self._last = (stage, now)
            self.store.set_progress(self.job["id"], f"{stage} {done}/{total}")

    def cleanup(self, fn) -> None:
        """Register something to run when the job reaches a final state (not when it will be retried)."""
        self._cleanups.append(fn)

    @contextlib.contextmanager
    def hold(self, token: str):
        sem = self.runner.tokens.get(token)
        if sem is None:
            yield
            return
        while not sem.acquire(timeout=0.25):
            if self.cancel.is_set():
                raise Cancelled("cancelled while waiting for " + token)
        try:
            yield
        finally:
            sem.release()

    def step(self, name: str, fn, valid=None):
        """Run fn once per job. If an earlier attempt finished it (and `valid(result)` still holds), reuse that."""
        prev = self.store.step_result(self.job["id"], name)
        if prev is not None and (valid is None or valid(prev)):
            self.store.note(self.job["id"], f"step {name} skipped", "already done by an earlier attempt")
            return prev
        res = fn()
        self.store.step_done(self.job["id"], name, res)
        return res


def _free(path: Path) -> int:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(p).free


def _fields(cls, d: dict | None):
    d = d or {}
    ok = {f.name for f in fields(cls)}
    bad = set(d) - ok
    if bad:
        raise NonRetryable(f"unknown setting(s) for {cls.__name__}: {', '.join(sorted(bad))}")
    return cls(**d)


def _render_step(ctx: JobContext, p: dict, work: Path | None, edl: EDL | None = None):
    edl, out = edl or EDL.load(p["edl"]), Path(p["out"])
    prof = _fields(RenderProfile, p.get("render"))
    need = ctx.runner.config.min_free_bytes
    for where in (out.parent, work or out.parent):
        if _free(where) < need:
            raise JobError(f"not enough free disk space near {where} (need {need // 2**20} MB)")

    def run():
        with ctx.hold("cpu"):
            r = render(edl, p["cache"], out, profile=prof, progress=ctx.progress, cancel=ctx.cancel, work_dir=work)
        st = out.stat()
        return {"output": str(out), "frames": r.actual_frames, "size": st.st_size, "mtime_ns": st.st_mtime_ns,
                "copied_frames": r.copied_frames}

    def valid(r):
        try:
            st = Path(r["output"]).stat()
        except OSError:
            return False
        return st.st_size == r["size"] and st.st_mtime_ns == r["mtime_ns"]
    return edl, ctx.step("render", run, valid)


def _xdcam_profile(p: dict) -> XDCAMProfile | None:
    """`"xdcam": true` (house spec) or a dict of XDCAMProfile settings. Absent or false: ordinary mp4 delivery."""
    x = p.get("xdcam")
    if not x:
        return None
    return _fields(XDCAMProfile, x if isinstance(x, dict) else None)


def _mix_check(p: dict, edl: EDL):
    """V7.1: fit the voice-over and music windows to the planned programme BEFORE any rendering. -> (resolved mix or None, warnings)."""
    spec = p.get("mix")
    if not spec:
        return None, []
    from . import mix as mixer
    from .fcpxml import probe_media
    total = float(edl.frame_rate.frames_to_seconds(edl.total_frames))
    try:
        return mixer.resolve(spec, total, lambda f: probe_media(f).get("audio_seconds"))
    except mixer.MixError as e:
        raise NonRetryable(str(e)) from None                       # the person's settings, not a glitch: do not retry


def _mix_step(ctx: JobContext, p: dict, mp4, work: Path | None):
    """V7.1: lay the voice-over and the music on the rendered programme (picture untouched). Returns the path to carry on with."""
    spec = p.get("mix")
    if not spec:
        return mp4
    from . import mix as mixer
    from .fcpxml import probe_media
    mp4 = Path(mp4)
    out = (work or mp4.parent) / "mixed" / mp4.name              # the same file name, so the delivery name does not change
    out.parent.mkdir(parents=True, exist_ok=True)
    prof = _fields(RenderProfile, p.get("render"))

    def run():
        m = probe_media(mp4)
        total = float(m.get("video_seconds") or 0)
        try:
            r, warns = mixer.resolve(spec, total, lambda f: probe_media(f).get("audio_seconds"))
            with ctx.hold("cpu"):
                loud_note = mixer.apply_mix(mp4, out, r, total, bool(m.get("has_audio")), int(m.get("audio_channels") or 2),
                                            rate=int(prof.sample_rate), bitrate=str(prof.audio_bitrate), cancel=ctx.cancel, loudness=prof)
        except mixer.MixError as e:
            raise NonRetryable(str(e)) from None
        qc = mp4.with_suffix(".qc.txt")
        if qc.is_file():
            text = qc.read_text(encoding="utf-8", errors="replace")
            add = [f"Voice-over/music: mixed ({', '.join(k for k in ('voice-over' if r.get('vo') else '', 'music' if r.get('bgm') else '') if k)})"]
            if loud_note:
                add.append(f"Loudness (after the mix): {loud_note}")
            out.with_suffix(".qc.txt").write_text(text.rstrip("\n") + "\n\n" + "\n".join(add) + "\n", encoding="utf-8")
        st = out.stat()
        return {"output": str(out), "size": st.st_size, "mtime_ns": st.st_mtime_ns, "warnings": warns}

    def valid(r):
        try:
            st = Path(r["output"]).stat()
        except OSError:
            return False
        return st.st_size == r["size"] and st.st_mtime_ns == r["mtime_ns"]
    return ctx.step("mix", run, valid)["output"]


def _xdcam_step(ctx: JobContext, p: dict, mp4, work: Path | None):
    """With xdcam on: encode the rendered programme to the broadcast MXF (once per job) and return its path.
    V7.1: a voice-over / music mix, when asked for, is laid on the rendered programme first."""
    mp4 = _mix_step(ctx, p, mp4, work)
    x = _xdcam_profile(p)
    if x is None:
        return mp4
    mp4 = Path(mp4)
    mxf = (work or mp4.parent) / f"{mp4.stem}.{x.container}"
    need = ctx.runner.config.min_free_bytes
    if _free(mxf.parent) < need:
        raise JobError(f"not enough free disk space near {mxf.parent} (need {need // 2**20} MB)")

    def run():
        with ctx.hold("cpu"):
            r = to_xdcam(mp4, mxf, x, cancel=ctx.cancel)
        qc = mp4.with_suffix(".qc.txt")
        if qc.is_file():                                   # the render report travels with the broadcast file
            shutil.copyfile(qc, mxf.with_suffix(".qc.txt"))
        st = mxf.stat()
        return {"output": str(mxf), "frames": r.frames, "size": st.st_size, "mtime_ns": st.st_mtime_ns}

    def valid(r):
        try:
            st = Path(r["output"]).stat()
        except OSError:
            return False
        return st.st_size == r["size"] and st.st_mtime_ns == r["mtime_ns"]
    return ctx.step("xdcam", run, valid)["output"]


def _deliver(ctx: JobContext, p: dict, src, frames):
    x = _xdcam_profile(p)
    name = p.get("name")
    if x is not None and name and not name.lower().endswith("." + x.container):
        name = str(Path(name).with_suffix("." + x.container))
    with ctx.hold("net"):
        d = deliver(src, p["dest"], name, p.get("staging"), frames,
                    rules=_fields(VerifyProfile, p.get("rules")), delivery=_fields(DeliveryProfile, p.get("delivery")),
                    progress=ctx.progress, cancel=ctx.cancel, xdcam=x)
    res = {"sha256": d.sha256, "destination": str(d.destination), "size": d.size, "message": d.message}
    if d.state == "waiting":
        res["staged"] = str(d.staged)
        return {"state": WAITING, "result": res}
    return {"state": DONE, "result": res}


def h_programme(ctx: JobContext, job: dict) -> dict:
    """Render an edit list, then verify and deliver the result."""
    p = job["payload"]
    work = Path(ctx.runner.config.work_root) / f"job-{job['id']}"
    ctx.cleanup(lambda: shutil.rmtree(work, ignore_errors=True))
    edl, rendered = _render_step(ctx, p, work)
    return _deliver(ctx, p, _xdcam_step(ctx, p, rendered["output"], work), edl.total_frames)


def h_render(ctx: JobContext, job: dict) -> dict:
    p = job["payload"]
    work = Path(ctx.runner.config.work_root) / f"job-{job['id']}"
    ctx.cleanup(lambda: shutil.rmtree(work, ignore_errors=True))
    _, r = _render_step(ctx, p, work)
    return {"state": DONE, "result": r}


def h_verify(ctx: JobContext, job: dict) -> dict:
    p = job["payload"]
    frames = EDL.load(p["edl"]).total_frames if p.get("edl") else None
    with ctx.hold("cpu"):
        res = verify(p["file"], frames, rules=_fields(VerifyProfile, p.get("rules")), cancel=ctx.cancel,
                     xdcam=_xdcam_profile(p))
    out = {"passed": res.passed, "report": res.report(str(p["file"]))}
    if not res.passed:
        raise NonRetryable("verification " + res.summary())
    return {"state": DONE, "result": out}


def h_deliver(ctx: JobContext, job: dict) -> dict:
    p = job["payload"]
    frames = EDL.load(p["edl"]).total_frames if p.get("edl") else None
    return _deliver(ctx, p, p["file"], frames)


def h_edit(ctx: JobContext, job: dict) -> dict:
    """One clip, the parts to keep (or cut): conform, plan, render, verify, deliver. This is what the UI submits."""
    p = job["payload"]
    work = Path(ctx.runner.config.work_root) / f"job-{job['id']}"
    ctx.cleanup(lambda: shutil.rmtree(work, ignore_errors=True))
    cfg = ProjectConfig()
    fr = FrameRate(cfg.fps)
    with ctx.hold("cpu"):
        res = conform(p["clip"], p["cache"], cfg)
    total = master_frames(res.conformed, fr)
    ranges = parse_keep_ranges(p.get("keep") or p["cut"], fr)
    if not p.get("keep"):
        ranges = invert_ranges(ranges, total)
    edl = EDL(p.get("title") or "Programme", cfg.fps)
    edl.add_source("A", res)
    shift, sound = 0, None
    if p.get("audio"):                                   # sound from a separate clip, at the offset the editor confirmed
        if p.get("audio_lag_ms") is None:
            raise NonRetryable("a separate sound clip needs a confirmed offset (audio_lag_ms)")
        with ctx.hold("cpu"):
            edl.add_source("S", conform_for_audio(p["audio"], p["cache"], cfg))
        shift, sound = lag_to_shift_samples(float(p["audio_lag_ms"]) / 1000.0, RenderProfile().sample_rate), "S"
    edl.add_ranges("A", ranges, total_frames=total, audio_shift_samples=shift, audio_source=sound)
    edl, rendered = _render_step(ctx, p, work, edl)
    return _deliver(ctx, p, _xdcam_step(ctx, p, rendered["output"], work), edl.total_frames)


def _plan_step(ctx: JobContext, p: dict, build) -> tuple[EDL, dict]:
    """Make the edit list once per job: a retry or restart reuses it (Auto Shots is random, so it must not be redone)."""
    def run():
        edl, info = build()
        return {"edl": edl.to_dict(), "info": info}
    r = ctx.step("plan", run, lambda r: True)
    return EDL.from_dict(r["edl"]), r["info"]


def _cut_config(p: dict):
    from .autocut import CutConfig
    allowed = {"shot_min", "shot_max", "buffer_seconds", "quality_filter", "dup_filter"}
    return CutConfig(**{k: v for k, v in (p.get("cut") or {}).items() if k in allowed}).sanitised()


def _plan_builder(ctx: JobContext, job: dict):
    """The function that makes this job's edit list: one of the automatic modes, or an interview."""
    from .autocut import keeps_from_items, load_materials, plan_edl
    from .interview import plan_interview
    p = job["payload"]
    cfg = ProjectConfig()
    mode = "interview" if job["kind"] == "interview" else p.get("mode", "auto")
    if mode == "interview":
        def build():
            with ctx.hold("cpu"):
                return plan_interview(p.get("title") or "Interview", p["clips"], p["cache"], cfg, recorder=p.get("recorder"),
                                      wide=int(p.get("wide", 0)), pattern=p.get("pattern") or "", insync=bool(p.get("insync")),
                                      accept_sync=bool(p.get("accept_sync")), seconds=p.get("dur"), progress=ctx.progress,
                                      wide_every=float(p.get("wide_every") or 0), wide_len=float(p.get("wide_len") or 4),
                                      words=p.get("words", True) is not False, tighten=p.get("tighten") or "off",
                                      fillers=bool(p.get("fillers")), cleanup_skip=p.get("cleanup_skip") or (), anchors=p.get("anchors") or ())
        return build
    ccfg = _cut_config(p)
    secs = p.get("dur")
    if mode != "block":
        if not isinstance(secs, (int, float)) or isinstance(secs, bool) or secs <= 0:
            raise NonRetryable("give the length to cut to (seconds)")
        if p.get("buffer"):
            secs = secs + ccfg.buffer_seconds
    fr = FrameRate(cfg.fps)

    def build():
        with ctx.hold("cpu"):
            results, mats, ids = load_materials(p["clips"], p["cache"], cfg, progress=ctx.progress)
        keeps = keeps_from_items(p.get("protect") or [], ids, fr)
        from .autocut import DEFAULT_STRATEGY
        relevance = None
        if mode == "auto" and str(p.get("story_text") or "").strip():
            from .editorial import Relevance, notes_from_items
            relevance = Relevance(str(p["story_text"]), notes_from_items(p.get("clip_notes") or [], ids))
        statement = None
        if mode == "auto" and str(p.get("statement") or "").strip():
            from .autocut import statement_from_item
            statement = statement_from_item(str(p["statement"]), ids, fr, p.get("statement_ends"))
        edl, plan = plan_edl(p.get("title") or "Programme", mats, results, mode, secs, ccfg, keeps,
                             p.get("quality") or "use", seed=p.get("seed", job["id"]), strategy=p.get("strategy") or DEFAULT_STRATEGY,
                             relevance=relevance, variety=p.get("variety", True) is not False, memory=_memory_for(p, ids),
                             statement=statement, accept_over=bool(p.get("accept_over")), learned_ec=p.get("learned_ec"))
        info = {"mode": plan.mode, "stats": plan.stats, "warnings": plan.warnings, "editorial": plan.decisions}
        with ctx.hold("cpu"):
            _audit_into(info, mats, edl, plan, mode, secs, ccfg, keeps)
        if plan.stats.get("memory_used"):
            info["notes"] = list(info.get("notes") or []) + [
                f"Edit memory: {plan.stats['memory_wrong']} shot(s) editors marked wrong before were pushed back, "
                f"{plan.stats['memory_right']} marked right before were favoured"]
        if p.get("learned_ec") and plan.stats.get("strategy") == "scored":
            info["notes"] = list(info.get("notes") or []) + [
                "Learned from editors' replacements: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in sorted(p["learned_ec"].items()))]
        if plan.stats.get("relevance"):
            info["notes"] = list(info.get("notes") or []) + ["Story relevance " + plan.stats["relevance"]]
        if plan.stats.get("statement"):
            st_ = plan.stats["statement"]
            info["notes"] = list(info.get("notes") or []) + [
                f"Statement {st_['from_s']}-{st_['to_s']} s of the clip: {plan.stats['picture_s']} s picture, then {plan.stats['statement_s']} s statement"]
        if plan.stats.get("statement_skipped"):
            info["notes"] = list(info.get("notes") or []) + [plan.stats["statement_skipped"]]
        return edl, info
    return build


def _memory_for(p: dict, ids: dict) -> list:
    """The verdicts frozen into the job (web.py), with the clip's file turned into its source id."""
    out = []
    for r in p.get("memory") or []:
        sid = ids.get(r.get("path"))
        if sid:
            out.append({"source": sid, "start": float(r["start"]), "end": float(r["end"]), "verdict": r["verdict"]})
    return out


def _audit_into(info: dict, mats, edl, plan, mode: str, secs, ccfg, keeps) -> None:
    """The reviewer's check of every piece (reason, evidence, confidence, review flag). It must never stop a plan from being made:
    if it fails, that is said in a note."""
    try:
        from .cutaudit import audit_cut
        log, checks, notes = audit_cut(mats, edl.segments, mode=mode, plan_mode=plan.mode, cfg=ccfg, requested_seconds=secs,
                                       keeps=keeps, left_out=plan.left_out, decisions=plan.decisions)
        info.update(decisions=log, checks=checks, left_out=plan.left_out, notes=notes)
    except Exception as e:                                      # noqa: BLE001
        info["notes"] = [f"the check of the pieces could not be made ({e})"]


def _plan_step(ctx: JobContext, p: dict, build) -> tuple[EDL, dict]:
    """Make the edit list once per job: a retry or restart reuses it (Auto Shots is random, so it must not be redone).
    The planned length is remembered under the story name so an export from the editor can be checked against it."""
    def run():
        edl, info = build()
        return {"edl": edl.to_dict(), "info": info}
    r = ctx.step("plan", run, lambda r: True)
    edl = EDL.from_dict(r["edl"])
    if p.get("story"):
        ctx.store.set_planned(p["story"], edl.total_frames)
    return edl, r["info"]


def h_autocut(ctx: JobContext, job: dict) -> dict:
    """Several clips, an automatic cut (auto shots, one block, story order) or an interview: plan, render, verify, deliver."""
    p = job["payload"]
    work = Path(ctx.runner.config.work_root) / f"job-{job['id']}"
    ctx.cleanup(lambda: shutil.rmtree(work, ignore_errors=True))
    edl, info = _plan_step(ctx, p, _plan_builder(ctx, job))
    _mix_check(p, edl)                                            # a voice-over or music window that does not fit stops the job before rendering
    edl, rendered = _render_step(ctx, p, work, edl)
    return _deliver(ctx, p, _xdcam_step(ctx, p, rendered["output"], work), edl.total_frames)


h_interview = h_autocut          # the plan builder reads payload["mode"] ("interview" or an automatic mode)


def h_timeline(ctx: JobContext, job: dict) -> dict:
    """The same plan, written as a Final Cut Pro timeline (FCPXML) for the editor to finish there, not rendered."""
    from .fcpxml import export_fcpxml
    p = job["payload"]
    edl, info = _plan_step(ctx, p, _plan_builder(ctx, job))
    mixed, mix_warns = _mix_check(p, edl)
    folder = Path(p["timeline_dir"])
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{p['story']}.fcpxml"
    k = 2
    while out.exists():
        out = folder / f"{p['story']}_{k}.fcpxml"
        k += 1

    def run():
        r = export_fcpxml(edl, out, event=p.get("event"), project=out.stem, field_order="upper first", number_pieces=True,
                          ref_layer=bool(p.get("ref_layer")), audio_role="dialogue", mix=mixed)
        return {"timeline": out.name, "frames": r.frames, "segments": r.segments, "warnings": list(r.warnings) + list(mix_warns),
                "mode": info.get("mode")}
    res = ctx.step("timeline", run, lambda r: (folder / r["timeline"]).is_file())
    return {"state": DONE, "result": res}


def h_autoplan(ctx: JobContext, job: dict) -> dict:
    """V3's planned-pieces strip: make the plan only (no render, no file) so the screen can show every piece before anything is
    sent, and offer 'use or skip the flagged shots' when the footage has dark, blown-out or blurred shots."""
    p = job["payload"]
    edl, info = _plan_step(ctx, p, _plan_builder(ctx, job))
    fr = FrameRate(ProjectConfig().fps)
    order = list(edl.sources)
    pieces = [{"source": Path(edl.sources[sg.source]["path"]).stem, "index": order.index(sg.source),
               "start": round(float(fr.frames_to_seconds(sg.in_frame)), 2), "seconds": round(float(fr.frames_to_seconds(sg.length)), 2)}
              for sg in edl.segments]
    total = round(float(fr.frames_to_seconds(edl.total_frames)), 2)
    stats = info.get("stats") or {}
    items = _piece_items(pieces, info.get("decisions") or [])
    flagged = int(stats.get("bad", 0) or 0)
    msg = f"plan: {len(pieces)} piece(s), {total:g} s" + (
        f"; {flagged} flagged shot(s) {'used' if stats.get('used_bad') else 'left out'}" if flagged else "")
    return {"state": DONE, "result": {"message": msg, "plan": {"mode": info.get("mode"), "pieces": pieces, "total": total,
                                                                "flagged": flagged, "used_flagged": bool(stats.get("used_bad")),
                                                                "seed": p.get("seed", job["id"]),
                                                                "stats": stats, "strategy": stats.get("strategy"),
                                                                "notes": info.get("notes") or [],
                                                                "warnings": info.get("warnings") or [],
                                                                "left_out": info.get("left_out") or [],
                                                                "checks": info.get("checks") or {},
                                                                "decisions": info.get("decisions") or [],
                                                                "cleanup": info.get("cleanup"),
                                                                "memory_asof": p.get("memory_asof"),
                                                                "items": items}}}


def _piece_items(pieces: list[dict], decisions: list[dict]) -> list[dict]:
    """For each planned piece, the reason, confidence and review flag of the decision that covers it (matched by time, because an
    interview plan has one decision per shot and an automatic plan one per piece). The screen shows these and takes verdicts on them."""
    spans = []
    for d in decisions:
        if "programme_from_s" in d:
            spans.append((d["programme_from_s"], d["programme_from_s"] + d["seconds"], d))
        else:
            spans.append((d.get("from_s", 0.0), d.get("to_s", 0.0), d))
    items, t = [], 0.0
    for i, p in enumerate(pieces):
        mid = t + p["seconds"] / 2
        t += p["seconds"]
        d = next((x for a, b, x in spans if a <= mid < b), None)
        item = {"piece": i + 1}
        if d is not None:
            item.update(reason=d.get("reason", ""), confidence=d.get("confidence"), review=bool(d.get("review")),
                        doubts=list(d.get("doubts") or []), cut_in=d.get("cut_in"))
        items.append(item)
    return items


def h_sync(ctx: JobContext, job: dict) -> dict:
    """Measure how a separate sound clip lines up with a picture clip's own sound, for an editor to confirm."""
    p = job["payload"]
    cfg = ProjectConfig()
    with ctx.hold("cpu"):
        ref = conform(p["clip"], p["cache"], cfg)
        ctx.progress("conform", 1, 3)
        tgt = conform_for_audio(p["audio"], p["cache"], cfg)
        ctx.progress("conform", 2, 3)
        try:
            data = review(ref, tgt, cfg)
        except SyncError as e:
            raise NonRetryable(str(e)) from None
    ctx.progress("sync", 3, 3)
    lag = f"{data['lag_ms']:+.0f} ms ({data['lag_frames']:+d} frames)"
    msg = (f"sound is {lag} against the picture's audio, confidence {data['ratio']}" if data["confident"] else
           f"LOW CONFIDENCE ({lag}, ratio {data['ratio']}): confirm the match on the waveform")
    return {"state": DONE, "result": {"message": msg, "sync": data,
                                      "_wavs": {"reference": str(ref.sync_audio), "target": str(tgt.sync_audio)}}}


HANDLERS = {"edit": h_edit, "autocut": h_autocut, "interview": h_interview, "timeline": h_timeline, "autoplan": h_autoplan, "sync": h_sync, "programme": h_programme, "render": h_render, "verify": h_verify, "deliver": h_deliver}
NON_RETRYABLE = (NonRetryable, VerificationFailed, PlanError, SyncError)


class Runner:
    def __init__(self, store: JobStore, config: RunnerConfig | None = None, handlers: dict | None = None):
        self.store, self.config = store, config or RunnerConfig()
        self.handlers = handlers or HANDLERS
        self.tokens = {k: threading.BoundedSemaphore(v) for k, v in self.config.tokens.items()}
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._running: dict[int, JobContext] = {}
        self._lock = threading.Lock()
        self._last_flush = 0.0

    # lifecycle
    def start(self) -> "Runner":
        n = self.store.recover()
        if n:
            _log("recovered jobs after restart", count=n)
        self._clean_orphan_work()
        self._stop.clear()
        for i in range(self.config.workers):
            t = threading.Thread(target=self._worker, name=f"worker-{i}", daemon=True)
            t.start()
            self._threads.append(t)
        m = threading.Thread(target=self._monitor, name="monitor", daemon=True)
        m.start()
        self._threads.append(m)
        return self

    def stop(self, timeout: float = 30.0) -> None:
        """Stop politely: running jobs are interrupted and go back in the queue to resume later."""
        self._stop.set()
        with self._lock:
            for ctx in self._running.values():
                ctx.shutdown = True
                ctx.cancel.set()
        for t in self._threads:
            t.join(timeout)
        self._threads.clear()

    def run_until_idle(self, timeout: float | None = None) -> bool:
        """Block until nothing is queued or running. Returns False on timeout."""
        end = time.monotonic() + timeout if timeout else None
        while True:
            c = self.store.stats()["counts"]
            if c[QUEUED] == 0 and c[RUNNING] == 0:
                return True
            if end and time.monotonic() > end:
                return False
            time.sleep(0.1)

    def health(self) -> dict:
        alive = sum(t.is_alive() for t in self._threads if t.name.startswith("worker"))
        s = self.store.stats()
        return {"ok": alive == self.config.workers and not self._stop.is_set(), "workers_alive": alive,
                "workers_expected": self.config.workers, **s}

    # internals
    def _clean_orphan_work(self) -> None:
        root = Path(self.config.work_root)
        if not root.is_dir():
            return
        live = {f"job-{j['id']}" for s in ACTIVE for j in self.store.list(s, 10000)}
        for d in root.iterdir():
            if d.is_dir() and d.name.startswith("job-") and d.name not in live:
                shutil.rmtree(d, ignore_errors=True)

    def _monitor(self) -> None:
        while not self._stop.wait(0.5):
            with self._lock:
                running = list(self._running.items())
            for jid, ctx in running:
                if self.store.cancel_requested(jid):
                    ctx.cancel.set()
            if time.monotonic() - self._last_flush >= self.config.flush_interval:
                self._last_flush = time.monotonic()
                try:
                    self.flush_waiting()
                except Exception:
                    log.exception("flushing waiting deliveries failed")

    def flush_waiting(self) -> int:
        """Retry delivery of staged files; mark their jobs done. Returns how many were delivered."""
        waiting = self.store.list(WAITING, 1000)
        n = 0
        for staging in {j["payload"].get("staging") for j in waiting if j["payload"].get("staging")}:
            for d in flush(staging):
                if not d.delivered:
                    continue
                for j in waiting:
                    r = j["result"] or {}
                    if r.get("sha256") == d.sha256 and r.get("destination") == str(d.destination):
                        self.store.finish(j["id"], DONE, {**r, "message": d.message})
                        n += 1
        return n

    def _worker(self) -> None:
        while not self._stop.is_set():
            job = self.store.claim()
            if job is None:
                self._stop.wait(self.config.poll)
                continue
            self._execute(job)

    def _execute(self, job: dict) -> None:
        jid, ctx = job["id"], JobContext(self, job)
        with self._lock:
            self._running[jid] = ctx
        _log("job started", job=jid, kind=job["kind"], attempt=job["attempts"])
        final = True
        try:
            handler = self.handlers.get(job["kind"])
            if handler is None:
                raise NonRetryable(f"unknown job kind {job['kind']!r}")
            out = handler(ctx, job) or {}
            self.store.finish(jid, out.get("state", DONE), out.get("result"))
            _log("job finished", job=jid, state=out.get("state", DONE))
        except BaseException as e:
            if ctx.cancel.is_set() or isinstance(e, Cancelled):
                if ctx.shutdown:                                 # we are stopping: resume next start
                    self.store.retry_later(jid, 0, "interrupted by shutdown", count_attempt=False)
                    final = False
                else:
                    self.store.finish(jid, CANCELLED, error="cancelled")
            elif isinstance(e, NON_RETRYABLE) or (isinstance(e, DeliverError) and "not a plain file name" in str(e)):
                detail = e.result.report() if isinstance(e, VerificationFailed) else ""
                self.store.finish(jid, FAILED, error=str(e))
                if detail:
                    self.store.note(jid, "verification report", detail)
                _log("job failed", logging.WARNING, job=jid, error=str(e))
            elif job["attempts"] < job["max_attempts"]:
                delay = self.config.retry_delay * 2 ** (job["attempts"] - 1)
                self.store.retry_later(jid, delay, f"{type(e).__name__}: {e}")
                _log("job will retry", logging.WARNING, job=jid, error=str(e), delay=delay)
                final = False
            else:
                self.store.finish(jid, FAILED, error=f"{type(e).__name__}: {e}")
                _log("job failed", logging.ERROR, job=jid, error=str(e))
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
        finally:
            with self._lock:
                self._running.pop(jid, None)
            if final:
                for fn in ctx._cleanups:
                    with contextlib.suppress(Exception):
                        fn()
