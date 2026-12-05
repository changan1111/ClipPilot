import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from unittest import mock

from newsedit_core import EDL, InstanceLock, JobError, JobStore, Runner, RunnerConfig, conform, preflight, render
from newsedit_core import jobs as jobs_mod
from newsedit_core.config import RenderProfile
from newsedit_core.preflight import ntp_offset, ok
from newsedit_core.proc import Stalled, ToolError, run
from tests.golden import make_programme


class WatchdogTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "uses sleep")
    def test_silent_tool_is_killed_as_stalled(self):
        with tempfile.TemporaryDirectory() as t:
            t0 = time.time()
            with self.assertRaises(Stalled):
                run(["sleep", "20"], timeout=60, stall_file=Path(t) / "progress.txt", stall_timeout=1.0)
            self.assertLess(time.time() - t0, 5)

    def test_tool_that_keeps_reporting_is_left_alone(self):
        with tempfile.TemporaryDirectory() as t:
            pf = Path(t) / "progress.txt"
            code = ("import time,sys\nfor i in range(12):\n  open(sys.argv[1],'a').write('x'); time.sleep(0.25)\n")
            r = run([sys.executable, "-c", code, str(pf)], timeout=30, stall_file=pf, stall_timeout=1.0)
            self.assertEqual(r.returncode, 0)

    def test_stalled_is_a_tool_error(self):
        self.assertTrue(issubclass(Stalled, ToolError))


class LockTests(unittest.TestCase):
    def test_second_instance_is_refused_and_lock_is_released(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "q.lock"
            a = InstanceLock(p).acquire()
            with self.assertRaises(JobError):
                InstanceLock(p).acquire()
            a.release()
            InstanceLock(p).acquire().release()


class StoreTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.store = JobStore(Path(self._t.name) / "q.db")

    def tearDown(self):
        self._t.cleanup()

    def test_priority_then_order(self):
        a = self.store.submit("x", {}, priority=0)
        b = self.store.submit("x", {}, priority=5)
        c = self.store.submit("x", {}, priority=0)
        self.assertEqual([self.store.claim()["id"] for _ in range(3)], [b, a, c])
        self.assertIsNone(self.store.claim())

    def test_retry_is_not_claimed_before_its_time(self):
        j = self.store.submit("x", {})
        self.store.claim()
        self.store.retry_later(j, 100, "boom")
        self.assertIsNone(self.store.claim())
        self.assertEqual(self.store.claim(time.time() + 200)["id"], j)

    def test_recover_requeues_running_jobs_but_stops_crash_loops(self):
        a = self.store.submit("x", {}, max_attempts=3)
        b = self.store.submit("x", {}, max_attempts=1)
        self.store.claim()
        self.store.claim()
        self.assertEqual(self.store.recover(), 2)
        self.assertEqual(self.store.get(a)["state"], "queued")
        self.assertEqual(self.store.get(b)["state"], "failed")

    def test_cancel_queued_and_running(self):
        a = self.store.submit("x", {})
        self.assertEqual(self.store.request_cancel(a), "cancelled")
        b = self.store.submit("x", {})
        self.store.claim()
        self.assertEqual(self.store.request_cancel(b), "cancelling")
        self.assertTrue(self.store.cancel_requested(b))
        self.store.finish(b, "done")
        with self.assertRaises(JobError):
            self.store.request_cancel(b)

    def test_steps_and_journal(self):
        j = self.store.submit("x", {})
        self.store.step_done(j, "render", {"a": 1})
        self.assertEqual(self.store.step_result(j, "render"), {"a": 1})
        self.assertIsNone(self.store.step_result(j, "other"))
        events = [e["event"] for e in self.store.events(j)]
        self.assertEqual(events[:2], ["submitted", "step render done"])

    def test_survives_reopen(self):
        j = self.store.submit("x", {"k": "v"})
        again = JobStore(self.store.path)
        self.assertEqual(again.get(j)["payload"], {"k": "v"})


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = Path(self._t.name)
        self.store = JobStore(self.root / "q.db")
        self.cfg = RunnerConfig(workers=1, poll=0.05, retry_delay=0.0, work_root=str(self.root / "work"),
                                flush_interval=3600, min_free_bytes=0)

    def tearDown(self):
        self._t.cleanup()

    def runner(self, handlers, **kw):
        return Runner(self.store, replace(self.cfg, **kw), handlers)

    def test_runs_a_job_and_records_the_result(self):
        r = self.runner({"x": lambda ctx, job: {"result": {"n": job["payload"]["n"] * 2}}}).start()
        try:
            j = self.store.submit("x", {"n": 21})
            self.assertTrue(r.run_until_idle(20))
            self.assertEqual(self.store.get(j)["state"], "done")
            self.assertEqual(self.store.get(j)["result"], {"n": 42})
            self.assertTrue(r.health()["ok"])
        finally:
            r.stop()

    def test_retries_then_succeeds(self):
        calls = []

        def flaky(ctx, job):
            calls.append(1)
            if len(calls) < 3:
                raise OSError("share hiccup")
            return {}
        r = self.runner({"x": flaky}).start()
        try:
            j = self.store.submit("x", {}, max_attempts=3)
            self.assertTrue(r.run_until_idle(20))
            self.assertEqual(self.store.get(j)["state"], "done")
            self.assertEqual(len(calls), 3)
        finally:
            r.stop()

    def test_gives_up_after_max_attempts_and_non_retryable_fails_at_once(self):
        def bad(ctx, job):
            raise OSError("always")

        def hopeless(ctx, job):
            raise jobs_mod.NonRetryable("no point")
        r = self.runner({"bad": bad, "hopeless": hopeless}).start()
        try:
            a = self.store.submit("bad", {}, max_attempts=2)
            b = self.store.submit("hopeless", {}, max_attempts=5)
            self.assertTrue(r.run_until_idle(20))
            self.assertEqual(self.store.get(a)["state"], "failed")
            self.assertEqual(self.store.get(a)["attempts"], 2)
            self.assertEqual(self.store.get(b)["state"], "failed")
            self.assertEqual(self.store.get(b)["attempts"], 1)
        finally:
            r.stop()

    def test_step_is_not_repeated_after_a_restart(self):
        ran = []
        fail_once = [True]

        def h(ctx, job):
            ctx.step("one", lambda: ran.append("one") or {"v": 1})
            if fail_once:
                fail_once.clear()
                raise OSError("crash after step one")
            ctx.step("two", lambda: ran.append("two") or {"v": 2})
            return {}
        r = self.runner({"x": h}).start()
        try:
            j = self.store.submit("x", {})
            self.assertTrue(r.run_until_idle(20))
            self.assertEqual(self.store.get(j)["state"], "done")
            self.assertEqual(ran, ["one", "two"])
        finally:
            r.stop()

    def test_cancel_a_running_job(self):
        started = threading.Event()

        def slow(ctx, job):
            started.set()
            while not ctx.cancel.wait(0.05):
                pass
            raise jobs_mod.Cancelled("stop")
        r = self.runner({"x": slow}).start()
        try:
            j = self.store.submit("x", {})
            self.assertTrue(started.wait(10))
            self.store.request_cancel(j)
            self.assertTrue(r.run_until_idle(20))
            self.assertEqual(self.store.get(j)["state"], "cancelled")
        finally:
            r.stop()

    def test_shutdown_puts_the_job_back_without_using_an_attempt(self):
        started = threading.Event()

        def slow(ctx, job):
            started.set()
            ctx.cancel.wait(30)
            raise jobs_mod.Cancelled("stop")
        r = self.runner({"x": slow}).start()
        j = self.store.submit("x", {}, max_attempts=1)
        self.assertTrue(started.wait(10))
        r.stop()
        job = self.store.get(j)
        self.assertEqual((job["state"], job["attempts"]), ("queued", 0))

    def test_tokens_limit_parallel_use(self):
        active, peak, lock = [0], [0], threading.Lock()

        def h(ctx, job):
            with ctx.hold("cpu"):
                with lock:
                    active[0] += 1
                    peak[0] = max(peak[0], active[0])
                time.sleep(0.15)
                with lock:
                    active[0] -= 1
            return {}
        r = self.runner({"x": h}, workers=3, tokens={"cpu": 1}).start()
        try:
            for _ in range(4):
                self.store.submit("x", {})
            self.assertTrue(r.run_until_idle(30))
            self.assertEqual(peak[0], 1)
        finally:
            r.stop()

    def test_restart_recovers_a_job_that_was_running(self):
        j = self.store.submit("x", {})
        self.store.claim()                                  # "the process died here"
        r = self.runner({"x": lambda ctx, job: {}}).start()
        try:
            self.assertTrue(r.run_until_idle(20))
            self.assertEqual(self.store.get(j)["state"], "done")
            self.assertIn("recovered", [e["event"] for e in self.store.events(j)])
        finally:
            r.stop()

    def test_orphan_work_folders_are_removed_live_ones_kept(self):
        work = self.root / "work"
        live = self.store.submit("x", {})
        (work / f"job-{live}").mkdir(parents=True)
        (work / "job-9999").mkdir()
        r = self.runner({"x": lambda ctx, job: {}})
        r._clean_orphan_work()
        self.assertTrue((work / f"job-{live}").exists())
        self.assertFalse((work / "job-9999").exists())


class PipelineTests(unittest.TestCase):
    """The real handlers: render, verify, deliver, with a failure in the middle."""

    @classmethod
    def setUpClass(cls):
        cls._t = tempfile.TemporaryDirectory()
        cls.root = Path(cls._t.name)
        make_programme(cls.root / "src.mp4", seconds=8)
        cls.cache = cls.root / "cache"
        res = conform(cls.root / "src.mp4", cls.cache)
        edl = EDL("bulletin", Fraction(25))
        edl.add_source("A", res)
        edl.add_ranges("A", [(10, 60), (100, 180)], total_frames=200)
        cls.edl_path = cls.root / "edl.json"
        edl.save(cls.edl_path)
        cls.edl = edl

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(dir=self.root))
        self.store = JobStore(self.d / "q.db")
        self.play = self.d / "playout"
        self.play.mkdir()
        self.runner = Runner(self.store, RunnerConfig(poll=0.05, retry_delay=0.0, work_root=str(self.d / "work"),
                                                      flush_interval=3600, min_free_bytes=0)).start()

    def tearDown(self):
        self.runner.stop()

    def payload(self, **kw):
        p = {"edl": str(self.edl_path), "out": str(self.d / "out" / "bulletin.mp4"), "cache": str(self.cache),
             "dest": str(self.play), "staging": str(self.d / "staging"),
             "delivery": {"retries": 0, "retry_delay": 0.0, "free_space_margin": 0}}
        p.update(kw)
        return p

    def test_programme_end_to_end(self):
        j = self.store.submit("programme", self.payload())
        self.assertTrue(self.runner.run_until_idle(120))
        job = self.store.get(j)
        self.assertEqual(job["state"], "done", job["error"])
        self.assertEqual(sorted(p.name for p in self.play.iterdir()), ["bulletin.mp4", "bulletin.qc.txt"])
        self.assertFalse((self.d / "work" / f"job-{j}").exists())

    def test_destination_down_then_flush_finishes_the_job(self):
        down = self.d / "mount" / "playout"
        j = self.store.submit("programme", self.payload(dest=str(down)))
        self.assertTrue(self.runner.run_until_idle(120))
        self.assertEqual(self.store.get(j)["state"], "waiting")
        self.assertEqual(self.runner.flush_waiting(), 0)
        down.mkdir(parents=True)
        self.assertEqual(self.runner.flush_waiting(), 1)
        self.assertEqual(self.store.get(j)["state"], "done")
        self.assertTrue((down / "bulletin.mp4").is_file())

    def test_bad_loudness_fails_with_a_report_and_delivers_nothing(self):
        j = self.store.submit("programme", self.payload(rules={"target_lufs": -10.0}))
        self.assertTrue(self.runner.run_until_idle(120))
        job = self.store.get(j)
        self.assertEqual(job["state"], "failed")
        self.assertEqual(job["attempts"], 1)
        self.assertEqual(list(self.play.iterdir()), [])
        self.assertIn("verification report", [e["event"] for e in self.store.events(j)])

    def test_unknown_setting_is_refused_not_ignored(self):
        j = self.store.submit("programme", self.payload(rules={"target_lufss": -10.0}))
        self.assertTrue(self.runner.run_until_idle(120))
        self.assertEqual(self.store.get(j)["state"], "failed")
        self.assertIn("unknown setting", self.store.get(j)["error"])

    def test_render_crash_resumes_at_the_unfinished_piece(self):
        """Fail on piece 3; the second attempt must re-encode only what was missing."""
        encoded = []
        import importlib
        render_mod = importlib.import_module("newsedit_core.render")
        real_run = render_mod.run

        def counting_run(cmd, *a, **kw):
            if cmd[0] == "ffmpeg" and "libx264" in cmd and "-frames:v" in cmd:
                encoded.append(cmd[cmd.index("-frames:v") + 1])
                if len(encoded) == 3 and not getattr(counting_run, "failed", False):
                    counting_run.failed = True
                    raise ToolError("simulated crash")
            return real_run(cmd, *a, **kw)
        with mock.patch.object(render_mod, "run", counting_run):
            j = self.store.submit("programme", self.payload(render={"chunk_frames": 25, "workers": 1}))
            self.assertTrue(self.runner.run_until_idle(180))
        job = self.store.get(j)
        self.assertEqual(job["state"], "done", job["error"])
        self.assertEqual(job["attempts"], 2)
        total_chunks = 6                                       # 50 frames -> 2 pieces, 80 frames -> 4 pieces
        self.assertEqual(len([e for e in encoded]), 3 + (total_chunks - 2), encoded)   # pieces 1 and 2 were kept


class RenderResumeTests(unittest.TestCase):
    def test_kept_pieces_are_reused_and_workdir_removed(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            make_programme(root / "s.mp4", seconds=6)
            res = conform(root / "s.mp4", root / "cache")
            edl = EDL("x", Fraction(25))
            edl.add_source("A", res)
            edl.add_ranges("A", [(0, 100)], total_frames=150)
            work = root / "work"
            ev = threading.Event()
            prof = RenderProfile(chunk_frames=25, workers=1)
            seen = []

            def stop_after_two(stage, done, total):
                seen.append(done)
                if done >= 2:
                    ev.set()
            with self.assertRaises(Exception):
                render(edl, root / "cache", root / "o.mp4", profile=prof, progress=stop_after_two, cancel=ev, work_dir=work)
            kept = sorted(p.name for p in work.glob("piece_*.mp4"))
            self.assertGreaterEqual(len(kept), 2)
            self.assertFalse(list(work.glob("*.tmp.mp4")))
            out = render(edl, root / "cache", root / "o.mp4", profile=prof, work_dir=work)
            self.assertEqual(out.actual_frames, 100)
            self.assertFalse(work.exists())


class PreflightTests(unittest.TestCase):
    def test_healthy_machine_is_ready(self):
        with tempfile.TemporaryDirectory() as t:
            play = Path(t) / "play"
            play.mkdir()
            checks = preflight(cache=Path(t) / "c", staging=Path(t) / "s", dest=play, db=Path(t) / "db" / "q.db", min_free_gb=0.001)
            self.assertTrue(ok(checks), [c for c in checks if c.status == "fail"])
            self.assertIn("selftest", {c.name for c in checks})

    def test_missing_playout_folder_fails_and_is_not_created(self):
        with tempfile.TemporaryDirectory() as t:
            gone = Path(t) / "mount" / "playout"
            checks = preflight(dest=gone, min_free_gb=0.001)
            self.assertFalse(ok(checks))
            self.assertFalse(gone.parent.exists())

    def test_not_enough_disk_fails(self):
        with tempfile.TemporaryDirectory() as t:
            checks = preflight(cache=t, min_free_gb=10 ** 9)
            self.assertIn("cache", {c.name for c in checks if c.status == "fail"})

    def _fake_ntp(self, shift: float):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))

        def serve():
            data, addr = sock.recvfrom(64)
            t = time.time() + shift
            pkt = bytearray(48)
            pkt[40:48] = struct.pack("!II", int(t) + 2208988800, int((t % 1) * 2 ** 32))
            sock.sendto(bytes(pkt), addr)
            sock.close()
        threading.Thread(target=serve, daemon=True).start()
        return sock.getsockname()[1]

    def test_clock_offset_is_measured(self):
        port = self._fake_ntp(shift=-10.0)              # server says it is 10 s earlier: we are 10 s ahead
        self.assertAlmostEqual(ntp_offset("127.0.0.1", port=port), 10.0, delta=0.5)

    def test_clock_check_fails_when_far_out(self):
        port = self._fake_ntp(shift=5.0)
        with mock.patch("newsedit_core.preflight.ntp_offset", lambda s: ntp_offset(s, port=port)):
            checks = preflight(ntp_server="127.0.0.1")
        self.assertIn("clock", {c.name for c in checks if c.status == "fail"})


if __name__ == "__main__":
    unittest.main()
