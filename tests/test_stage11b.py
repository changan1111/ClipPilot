import tempfile
import unittest
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

from newsedit_core import EDL, JobStore, PlanError, Runner, RunnerConfig, export_fcpxml, Segment
from newsedit_core.__main__ import main
from newsedit_core.interview import SyncNeedsConfirm, parse_pattern, plan_interview
from tests import test_web as tw
from tests.golden import MULTICAM_SET, RECORDER, make_cam, make_programme, make_recorder
from tests.test_autocut import make_shots

FAST = {"retries": 0, "retry_delay": 0.0, "free_space_margin": 0}


class Pattern(unittest.TestCase):
    def test_v3_pattern_syntax(self):
        self.assertEqual(parse_pattern("1:6, W:4, 2:5", ["a", "b"], "b"), [("a", 6.0), ("b", 4.0), ("b", 5.0)])
        self.assertIsNone(parse_pattern("  ", ["a", "b"], "b"))
        for bad in ("3:4", "x", "1:0", "1-4"):
            with self.assertRaises(PlanError, msg=bad):
                parse_pattern(bad, ["a", "b"], "b")


class Interview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._t = tempfile.TemporaryDirectory()
        cls.root = Path(cls._t.name)
        for name, kw in MULTICAM_SET.items():
            make_cam(cls.root / f"{name}.mp4", **kw)
        make_recorder(cls.root / "R.wav", **RECORDER)
        make_cam(cls.root / "X.mp4", index=3, lag=0.0, pic_off=0, seconds=8, seed=99)      # different sound: cannot be matched
        cls.cams = [str(cls.root / f"{n}.mp4") for n in "ABC"]

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def plan(self, **kw):
        return plan_interview("Talk", self.cams, self.root / "cache", **kw)

    def test_audio_follow_syncs_cameras_and_makes_a_valid_edit_list(self):
        edl, info = self.plan(recorder=str(self.root / "R.wav"), wide=2)
        edl.validate()
        self.assertEqual(info["mode"], "audio-follow")
        self.assertAlmostEqual(info["offsets_ms"]["B"], -1200, delta=40)           # B's clip time = timeline - 1.2 s
        self.assertAlmostEqual(info["offsets_ms"]["C"], 830, delta=40)
        self.assertIn("recorder", edl.sources)
        self.assertTrue(all(s.audio_source == "recorder" for s in edl.segments))   # sound from the recorder, sample-exact

    def test_pattern_follows_the_steps(self):
        edl, info = self.plan(pattern="1:3, 2:3, W:2", wide=2, seconds=8)
        self.assertEqual(info["mode"], "pattern")
        self.assertEqual([s.source for s in edl.segments[:3]], ["A", "B", "C"])
        self.assertEqual([round(s.length / 25) for s in edl.segments[:3]], [3, 3, 2])

    def test_cameras_started_together_skips_the_audio_match(self):
        edl, info = self.plan(insync=True, seconds=6)
        self.assertEqual(set(info["offsets_ms"].values()), {0.0})
        self.assertAlmostEqual(edl.total_frames / 25, 6, delta=0.2)

    def test_a_camera_that_cannot_be_matched_stops_the_cut_unless_accepted(self):
        files = [self.cams[0], str(self.root / "X.mp4")]
        with self.assertRaises(SyncNeedsConfirm) as cm:
            plan_interview("Talk", files, self.root / "cache")
        self.assertIn("X", cm.exception.weak)
        edl, info = plan_interview("Talk", files, self.root / "cache", accept_sync=True, seconds=6)
        edl.validate()
        self.assertIn("X", info["weak"])

    def test_refusals(self):
        with self.assertRaises(PlanError):
            plan_interview("t", self.cams[:1], self.root / "cache")
        with self.assertRaises(PlanError):
            plan_interview("t", self.cams, self.root / "cache", wide=7)

    def test_cli_interview(self):
        out = self.root / "iv.json"
        rc = main(["interview", *self.cams, "--recorder", str(self.root / "R.wav"), "--wide", "3", "--pattern", "1:3, 2:3",
                   "--dur", "6", "--out", str(out), "--cache", str(self.root / "cache")])
        self.assertEqual(rc, 0)
        EDL.load(out).validate()


class Jobs(unittest.TestCase):
    def run_job(self, root, kind, payload, timeout=300):
        store = JobStore(root / "q.db")
        runner = Runner(store, RunnerConfig(poll=0.05, retry_delay=0.0, work_root=str(root / "work"), flush_interval=3600,
                                            min_free_bytes=0)).start()
        try:
            j = store.submit(kind, payload)
            self.assertTrue(runner.run_until_idle(timeout))
        finally:
            runner.stop()
        return store.get(j)

    def common(self, root):
        (root / "play").mkdir(exist_ok=True)
        return {"out": str(root / "out" / "p.mp4"), "cache": str(root / "cache"), "dest": str(root / "play"),
                "staging": str(root / "stg"), "name": "p.mp4", "rules": {"loudness_severity": "warn"}, "delivery": FAST}

    def test_autocut_job_delivers_for_each_mode(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            make_shots(root / "s.mp4")
            for mode, extra in (("block", {}), ("story_order", {"dur": 16}), ("auto", {"dur": 12, "quality": "skip"})):
                job = self.run_job(root, "autocut", {"clips": [str(root / "s.mp4")], "mode": mode, **extra, **self.common(root)})
                self.assertEqual(job["state"], "done", job["error"])
                (root / "play" / "p.mp4").unlink()
                (root / "play" / "p.qc.txt").unlink(missing_ok=True)

    def test_autocut_job_without_a_length_fails_without_retry(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            make_shots(root / "s.mp4", seconds=4)
            job = self.run_job(root, "autocut", {"clips": [str(root / "s.mp4")], "mode": "auto", **self.common(root)})
            self.assertEqual((job["state"], job["attempts"]), ("failed", 1))

    def test_interview_job_that_cannot_match_a_camera_says_so(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            make_cam(root / "A.mp4", index=0, lag=0.0, pic_off=0, seconds=8)
            make_cam(root / "X.mp4", index=3, lag=0.0, pic_off=0, seconds=8, seed=99)
            job = self.run_job(root, "interview", {"clips": [str(root / "A.mp4"), str(root / "X.mp4")], **self.common(root)})
            self.assertEqual((job["state"], job["attempts"]), ("failed", 1))
            self.assertIn("Could not match the audio of: X", job["error"])


class WebAuto(tw.Env):
    def setUp(self):
        super().setUp()
        self.c.login("ed@news.test", "secret-pw")
        self.a, self.b = self.clip("a.mp4"), self.clip("b.mp4")

    def post(self, **kw):
        return self.c.req("POST", "/api/auto", kw)

    def test_a_valid_auto_cut_is_queued_with_its_options(self):
        st, js, _ = self.post(mode="auto", clips=[self.a, self.b], dur="1:00", buffer=True, quality="skip",
                              protect="a = 00:00:01:00-00:00:02:00", name="Flood")
        self.assertEqual(st, 201)
        j = self.app.store.get(js["id"])
        self.assertEqual(j["kind"], "autocut")
        p = j["payload"]
        self.assertEqual((p["mode"], p["dur"], p["buffer"], p["quality"], p["name"]), ("auto", 60, True, "skip", "Flood.mp4"))
        self.assertEqual(p["protect"], ["a = 00:00:01:00-00:00:02:00"])

    def test_one_block_needs_no_length_and_interview_becomes_an_interview_job(self):
        self.assertEqual(self.post(mode="block", clips=[self.a])[0], 201)
        st, js, _ = self.post(mode="interview", clips=[self.a, self.b], wide=1, pattern="1:4, W:3", insync=True)
        self.assertEqual(st, 201)
        j = self.app.store.get(js["id"])
        self.assertEqual((j["kind"], j["payload"]["wide"], j["payload"]["pattern"], j["payload"]["insync"]),
                         ("interview", 1, "1:4, W:3", True))

    def test_bad_requests_are_refused_with_400(self):
        outside = self.root / "outside" / "x.mp4"
        make_programme(outside, seconds=2)
        for kw in (dict(mode="nope", clips=[self.a]), dict(mode="auto", clips=[self.a]),                 # no length
                   dict(mode="auto", clips=[self.a], dur="0"), dict(mode="auto", clips=[]),
                   dict(mode="auto", clips=[str(outside)], dur="10"), dict(mode="auto", clips=[self.a, self.a], dur="10"),
                   dict(mode="auto", clips=[self.a], dur="10", quality="x"),
                   dict(mode="auto", clips=[self.a], dur="10", protect="nobody = 1s-2s"),
                   dict(mode="interview", clips=[self.a], wide=0), dict(mode="interview", clips=[self.a, self.b], wide=5),
                   dict(mode="interview", clips=[self.a, self.b], wide=0, pattern="9:4")):
            self.assertEqual(self.post(**kw)[0], 400, kw)

    def test_the_screen_assets_have_the_form(self):
        import newsedit_core
        ui = Path(newsedit_core.__file__).parent / "ui"
        self.assertIn('id="autoForm"', (ui / "index.html").read_text())
        self.assertIn("/api/auto", (ui / "app.js").read_text())


class Interlaced(unittest.TestCase):
    def test_1080i_option_marks_the_format(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            make_programme(root / "A.mp4", seconds=4)
            e = EDL("x", Fraction(25))
            e.sources["A"] = {"key": "a", "path": str(root / "A.mp4")}
            e.segments = [Segment("A", 0, 50)]
            media = {"A": {"path": str(root / "A.mp4"), "has_video": True, "has_audio": True, "width": 1920, "height": 1080,
                           "video_seconds": 4.0, "audio_seconds": 4.0}}
            export_fcpxml(e, root / "p.fcpxml", media=media, field_order="upper first")
            f = ET.parse(root / "p.fcpxml").getroot().find("resources/format")
            self.assertEqual((f.get("fieldOrder"), f.get("name"), f.get("frameDuration")),
                             ("upper first", "FFVideoFormat1080i50", "1/25s"))
            export_fcpxml(e, root / "q.fcpxml", media=media)
            self.assertIsNone(ET.parse(root / "q.fcpxml").getroot().find("resources/format").get("fieldOrder"))
            with self.assertRaises(Exception):
                export_fcpxml(e, root / "r.fcpxml", media=media, field_order="sideways")


if __name__ == "__main__":
    unittest.main()
