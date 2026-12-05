import json
import subprocess
import tempfile
import time
import unittest
from fractions import Fraction
from pathlib import Path

from newsedit_core import EDL, JobStore, Runner, RunnerConfig, XDCAMProfile, conform, check_spec, verify
from newsedit_core.__main__ import main
from tests import test_web as tw
from tests.golden import make_programme

FAST = {"retries": 0, "retry_delay": 0.0, "free_space_margin": 0}


def streams(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
                       capture_output=True, text=True)
    return json.loads(r.stdout)


class XDCAMJobs(unittest.TestCase):
    def run_job(self, root, kind, payload, timeout=240):
        store = JobStore(root / "q.db")
        runner = Runner(store, RunnerConfig(poll=0.05, retry_delay=0.0, work_root=str(root / "work"),
                                            flush_interval=3600, min_free_bytes=0)).start()
        try:
            j = store.submit(kind, payload)
            self.assertTrue(runner.run_until_idle(timeout))
        finally:
            runner.stop()
        return store, j, store.get(j)

    def test_programme_job_delivers_a_checked_mxf_with_the_render_report(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            make_programme(root / "a.mp4", seconds=6)
            res = conform(root / "a.mp4", root / "cache")
            e = EDL("job", Fraction(25))
            e.add_source("A", res)
            e.add_ranges("A", [(10, 60), (90, 140)], total_frames=150)
            e.save(root / "edl.json")
            play = root / "play"
            play.mkdir()
            store, j, job = self.run_job(root, "programme", {
                "edl": str(root / "edl.json"), "out": str(root / "out" / "p.mp4"), "cache": str(root / "cache"),
                "dest": str(play), "staging": str(root / "stg"), "xdcam": True, "name": "p.mp4",
                "rules": {"loudness_severity": "warn"}, "delivery": FAST})
            self.assertEqual(job["state"], "done", job["error"])
            self.assertEqual(sorted(p.name for p in play.iterdir()), ["p.mxf", "p.qc.txt"])
            self.assertEqual(job["result"]["destination"], str(play / "p.mxf"))
            d = streams(play / "p.mxf")
            v = next(s for s in d["streams"] if s["codec_type"] == "video")
            self.assertEqual((v["codec_name"], v["width"], v["height"], v["field_order"]), ("mpeg2video", 1920, 1080, "tt"))
            self.assertIn("mxf", d["format"]["format_name"])
            self.assertTrue(all(c.status != "fail" for c in check_spec(play / "p.mxf", XDCAMProfile())))
            self.assertEqual(store.step_result(j, "xdcam")["frames"], 100)
            qc = (play / "p.qc.txt").read_text()
            self.assertIn("xdcam", qc.lower())                                  # the spec checks are in the report
            self.assertEqual(len(list(Path(root / "work").glob("*"))), 0)       # work folder cleaned up

    def test_without_the_flag_nothing_changes(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            make_programme(root / "a.mp4", seconds=4)
            res = conform(root / "a.mp4", root / "cache")
            e = EDL("job", Fraction(25))
            e.add_source("A", res)
            e.add_ranges("A", [(0, 75)], total_frames=100)
            e.save(root / "edl.json")
            (root / "play").mkdir()
            _, _, job = self.run_job(root, "programme", {
                "edl": str(root / "edl.json"), "out": str(root / "out" / "p.mp4"), "cache": str(root / "cache"),
                "dest": str(root / "play"), "staging": str(root / "stg"), "rules": {"loudness_severity": "warn"},
                "delivery": FAST})
            self.assertEqual(job["state"], "done", job["error"])
            self.assertEqual(sorted(p.name for p in (root / "play").iterdir()), ["p.mp4", "p.qc.txt"])

    def test_deliver_job_refuses_a_file_that_is_not_to_spec(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            make_programme(root / "plain.mp4", seconds=3)
            (root / "play").mkdir()
            _, _, job = self.run_job(root, "deliver", {
                "file": str(root / "plain.mp4"), "dest": str(root / "play"), "xdcam": True,
                "rules": {"loudness_severity": "warn"}, "delivery": FAST})
            self.assertEqual(job["state"], "failed")
            self.assertEqual(list((root / "play").iterdir()), [])                # playout untouched

    def test_unknown_xdcam_setting_is_not_retried(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            make_programme(root / "plain.mp4", seconds=2)
            (root / "play").mkdir()
            _, _, job = self.run_job(root, "verify", {"file": str(root / "plain.mp4"), "xdcam": {"bitrate_mbps": 50}})
            self.assertEqual(job["state"], "failed")
            self.assertEqual(job["attempts"], 1)

    def test_cli_submit_carries_the_flag(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            self.assertEqual(main(["submit", "verify", "--db", str(root / "q.db"), "--file", str(root / "x.mxf"), "--xdcam"]), 0)
            self.assertTrue(JobStore(root / "q.db").get(1)["payload"]["xdcam"])

    def test_bad_audio_mode_in_a_job_fails_without_retry(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            make_programme(root / "plain.mp4", seconds=2)
            _, _, job = self.run_job(root, "verify", {"file": str(root / "plain.mp4"), "xdcam": {"audio_mode": "both"}})
            self.assertEqual(job["state"], "failed")
            self.assertEqual(job["attempts"], 1)


class XDCAMWeb(tw.Env):
    runner = True
    extra = {"xdcam_delivery": True}

    def test_edit_job_lands_in_playout_as_mxf(self):
        self.c.login("ed@news.test", "secret-pw")
        st, js, _ = self.c.req("POST", "/api/jobs", {"clip": self.clip(seconds=6), "keep": "1s-3s", "name": "Flood pkg"})
        self.assertEqual(st, 201)
        payload = self.app.store.get(js["id"])["payload"]
        self.assertEqual((payload["name"], payload["xdcam"]), ("Flood pkg.mxf", {"audio_mode": "pcr"}))
        end, job = time.time() + 240, None
        while time.time() < end:
            job = self.c.req("GET", f"/api/jobs/{js['id']}")[1]
            if job["state"] in ("done", "failed", "waiting"):
                break
            time.sleep(0.3)
        self.assertEqual(job["state"], "done", job)
        self.assertEqual(sorted(p.name for p in (self.root / "play").iterdir()), ["Flood pkg.mxf", "Flood pkg.qc.txt"])


class XDCAMWebDestination(tw.Env):
    extra = {"xdcam_delivery": True}

    def post(self, **kw):
        self.c.login("ed@news.test", "secret-pw")
        return self.c.req("POST", "/api/jobs", {"clip": self.clip(), "keep": "0s-1s", "name": "s", **kw})

    def test_the_editor_chooses_pcr_or_mcr(self):
        st, js, _ = self.post(destination="mcr")
        self.assertEqual(st, 201)
        self.assertEqual(self.app.store.get(js["id"])["payload"]["xdcam"], {"audio_mode": "mcr"})

    def test_default_is_the_server_setting_and_nonsense_is_refused(self):
        st, js, _ = self.post()
        self.assertEqual(self.app.store.get(js["id"])["payload"]["xdcam"], {"audio_mode": "pcr"})
        st, js, _ = self.c.req("POST", "/api/jobs", {"clip": self.clip("b.mp4"), "keep": "0s-1s", "name": "t",
                                                     "destination": "both"})
        self.assertEqual(st, 400)

    def test_the_screen_is_told_whether_to_offer_the_choice(self):
        self.c.login("ed@news.test", "secret-pw")
        self.assertTrue(self.c.req("GET", "/api/me")[1]["xdcam"])


class XDCAMWebMono(tw.Env):
    runner = True
    extra = {"xdcam_delivery": True}

    def test_mcr_edit_lands_as_one_mixed_track(self):
        self.c.login("ed@news.test", "secret-pw")
        st, js, _ = self.c.req("POST", "/api/jobs", {"clip": self.clip(seconds=6), "keep": "1s-3s", "name": "Mono pkg",
                                                     "destination": "mcr"})
        self.assertEqual(st, 201)
        end, job = time.time() + 240, None
        while time.time() < end:
            job = self.c.req("GET", f"/api/jobs/{js['id']}")[1]
            if job["state"] in ("done", "failed", "waiting"):
                break
            time.sleep(0.3)
        self.assertEqual(job["state"], "done", job)
        d = streams(self.root / "play" / "Mono pkg.mxf")
        self.assertEqual(sum(1 for x in d["streams"] if x["codec_type"] == "audio"), 8)


class XDCAMWebOff(tw.Env):
    def test_client_cannot_turn_it_on(self):
        self.c.login("ed@news.test", "secret-pw")
        st, js, _ = self.c.req("POST", "/api/jobs", {"clip": self.clip(), "keep": "0s-1s", "name": "s", "xdcam": True})
        self.assertEqual(st, 201)
        payload = self.app.store.get(js["id"])["payload"]
        self.assertNotIn("xdcam", payload)
        self.assertEqual(payload["name"], "s.mp4")


if __name__ == "__main__":
    unittest.main()
