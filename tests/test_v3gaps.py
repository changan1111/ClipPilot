import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime
from fractions import Fraction
from pathlib import Path

from newsedit_core import EDL, JobStore, Segment, XDCAMProfile, export_fcpxml, to_xdcam
from newsedit_core.config import DeliveryProfile, VerifyProfile
from newsedit_core.naming import story_name, story_slug
from newsedit_core.stagewatch import StageWatcher
from tests import test_web as tw
from tests.golden import make_programme

FAST = DeliveryProfile(retries=0, retry_delay=0.0, free_space_margin=0)
LOOSE = VerifyProfile(loudness_severity="warn")
WHEN = datetime(2026, 11, 28, 14, 32)


class Naming(unittest.TestCase):
    def test_v3_story_names(self):
        self.assertEqual(story_name("flood relief", WHEN), "281126_FLOOD_RELIEF_1432")
        self.assertEqual(story_name("281126_Flood", WHEN), "281126_FLOOD_1432")          # a typed date is kept
        self.assertEqual(story_name("", WHEN), "281126_NEWS_1432")
        self.assertEqual(story_slug("a/b&c"), "A_B_C")


class Store(unittest.TestCase):
    def test_planned_lengths_match_an_export_named_with_a_suffix(self):
        with tempfile.TemporaryDirectory() as t:
            s = JobStore(Path(t) / "q.db")
            s.set_planned("281126_FLOOD_1432", 1500)
            s.set_planned("281126_FLOOD_1432_B", 900)
            self.assertEqual(s.planned_for("281126_FLOOD_1432.mxf"), 1500)
            self.assertEqual(s.planned_for("281126_FLOOD_1432 final.mxf"), 1500)
            self.assertEqual(s.planned_for("281126_FLOOD_1432_B.mxf"), 900)             # the longest name wins
            self.assertIsNone(s.planned_for("other.mxf"))
            s.set_planned("281126_FLOOD_1432", 1600)
            self.assertEqual(s.planned_for("281126_FLOOD_1432.mxf"), 1600)

    def test_settings_roundtrip(self):
        with tempfile.TemporaryDirectory() as t:
            s = JobStore(Path(t) / "q.db")
            s.set_settings({"shot_min": 2, "quality_filter": False})
            self.assertEqual(s.get_settings(), {"shot_min": 2, "quality_filter": False})


class TimelineExport(unittest.TestCase):
    def test_v3_timeline_options(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            make_programme(root / "A.mp4", seconds=4)
            make_programme(root / "B.mp4", seconds=4)
            e = EDL("x", Fraction(25))
            for n in "AB":
                e.sources[n] = {"key": n, "path": str(root / f"{n}.mp4")}
            e.segments = [Segment("A", 25, 75), Segment("B", 0, 50), Segment("A", 80, 90)]
            export_fcpxml(e, root / "t.fcpxml", number_pieces=True, ref_layer=True, audio_role="dialogue", field_order="upper first")
            r = ET.parse(root / "t.fcpxml").getroot()
            clips = r.findall(".//spine/asset-clip")
            self.assertEqual([c.get("name") for c in clips], ["01_A", "02_B", "03_A"])
            self.assertEqual({c.get("audioRole") for c in clips}, {"dialogue"})
            # V6.2: every piece carries its own muted original, same source moment, same length, on lane -1
            for c, nm in zip(clips, ["ORIG_01_A", "ORIG_02_B", "ORIG_03_A"]):
                ref = c.find("asset-clip")
                self.assertIsNotNone(ref, nm)
                self.assertEqual((ref.get("lane"), ref.get("name")), ("-1", nm))
                self.assertEqual((ref.get("start"), ref.get("duration"), ref.get("ref")), (c.get("start"), c.get("duration"), c.get("ref")))
                self.assertEqual(ref.find("adjust-volume").get("amount"), "-96dB")
            self.assertEqual(r.find("resources/format").get("fieldOrder"), "upper first")

    def test_a_single_piece_is_not_numbered_and_plain_export_is_unchanged(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            make_programme(root / "A.mp4", seconds=4)
            e = EDL("x", Fraction(25))
            e.sources["A"] = {"key": "A", "path": str(root / "A.mp4")}
            e.segments = [Segment("A", 0, 50)]
            export_fcpxml(e, root / "t.fcpxml", number_pieces=True)
            c = ET.parse(root / "t.fcpxml").getroot().find(".//spine/asset-clip")
            self.assertEqual(c.get("name"), "A")
            self.assertIsNone(c.get("audioRole"))


class Watch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._t = tempfile.TemporaryDirectory()
        cls.root = Path(cls._t.name)
        make_programme(cls.root / "src.mp4", seconds=4)                                  # 100 frames
        to_xdcam(cls.root / "src.mp4", cls.root / "good.mxf")

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def setUp(self):
        self.stage, self.dest, self.stg = (self.root / n for n in ("stage", "play", "stg"))
        for d in (self.stage, self.dest):
            d.mkdir(exist_ok=True)
        for d in list(self.stage.iterdir()) + list(self.dest.iterdir()):
            d.unlink()
        self.planned = {}
        self.w = StageWatcher(self.stage, str(self.dest), str(self.stg), lambda n: self.planned.get(Path(n).stem),
                              xdcam=XDCAMProfile(), rules=LOOSE, delivery=FAST, enabled=True)

    def put(self, name="story.mxf", src="good.mxf"):
        p = self.stage / name
        p.write_bytes((self.root / src).read_bytes())
        return p

    def delivered(self):
        return sorted(x.name for x in self.dest.iterdir() if x.suffix == ".mxf")        # (the QC report .qc.txt goes beside it)

    def settle(self):
        """A file is judged on the second look (its size has stopped changing)."""
        self.w.poll()
        return self.w.poll()

    def test_a_passing_export_moves_to_the_playout(self):
        p = self.put()
        self.planned["story"] = 100
        self.assertEqual(self.settle(), 1)
        self.assertFalse(p.exists())
        self.assertEqual(self.delivered(), ["story.mxf"])
        self.assertEqual([e.status for e in self.w.events][:2], ["PASS", "CHECK"])

    def test_a_file_still_growing_is_left_alone(self):
        p = self.put()
        self.w.poll()
        p.write_bytes(p.read_bytes() + b"\0" * 10)                                        # still being exported
        self.assertEqual(self.w.poll(), 0)
        self.assertTrue(p.exists())

    def test_length_outside_the_tolerance_is_rejected_and_kept(self):
        p = self.put()
        self.planned["story"] = 400                                                       # 16 s planned, 4 s exported
        self.assertEqual(self.settle(), 1)
        self.assertTrue(p.exists())
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertIn("planned", self.w.events[0].detail)
        self.assertEqual(self.settle(), 0)                                                 # not judged again while unchanged

    def test_within_tolerance_and_unknown_plans_pass(self):
        self.planned["a"] = 100 + 50                                                      # 2 s off, tolerance is 3 s
        self.put("a.mxf")
        self.put("b.mxf")                                                                  # no plan known: length not judged
        self.w.poll()
        self.assertEqual(self.w.poll(), 2)
        self.assertEqual(self.delivered(), ["a.mxf", "b.mxf"])

    def test_a_wrong_format_is_rejected_with_the_reason_and_rechecked_when_replaced(self):
        p = self.stage / "plain.mp4"
        p.write_bytes((self.root / "src.mp4").read_bytes())
        self.assertEqual(self.settle(), 1)
        self.assertTrue(p.exists())
        self.assertEqual(self.w.events[0].status, "FAIL")
        self.assertIn("xdcam", self.w.events[0].detail.lower())
        p.write_bytes((self.root / "good.mxf").read_bytes())                              # the editor re-exports
        p.rename(self.stage / "plain.mxf")
        self.assertEqual(self.settle(), 1)
        self.assertEqual(self.delivered(), ["plain.mxf"])

    def test_off_means_nothing_is_touched(self):
        p = self.put()
        self.w.enabled = False
        self.assertEqual(self.settle(), 0)
        self.assertTrue(p.exists())

    def test_playout_down_holds_the_file_in_staging(self):
        w = StageWatcher(self.stage, str(self.root / "no" / "such" / "playout"), str(self.stg), lambda n: None,
                         xdcam=XDCAMProfile(), rules=LOOSE, delivery=FAST, enabled=True)
        p = self.put()
        w.poll()
        w.poll()
        self.assertFalse(p.exists())
        self.assertEqual(w.events[0].status, "WAIT")
        self.assertTrue(any(self.stg.rglob("story.mxf")))

    def test_dotfiles_and_other_types_are_ignored(self):
        (self.stage / ".hidden.mxf").write_bytes(b"x" * 10)
        (self.stage / "notes.txt").write_text("hi")
        self.assertEqual(self.settle(), 0)


class WebV3(tw.Env):
    runner = True
    extra = {"story_names": True}

    def setUp(self):
        super().setUp()
        self.c.login("ed@news.test", "secret-pw")

    def wait(self, jid, timeout=240):
        end = time.time() + timeout
        while time.time() < end:
            j = self.c.req("GET", f"/api/jobs/{jid}")[1]
            if j["state"] in ("done", "failed", "waiting", "cancelled"):
                return j
            time.sleep(0.3)
        self.fail("job did not finish")

    def test_make_timeline_then_download_it(self):
        a, b = self.clip("a.mp4", seconds=6), self.clip("b.mp4", seconds=6)
        st, js, _ = self.c.req("POST", "/api/auto", {"mode": "story_order", "clips": [a, b], "dur": "6", "name": "Flood",
                                                     "output": "timeline", "ref_layer": True})
        self.assertEqual(st, 201)
        j = self.wait(js["id"])
        self.assertEqual(j["state"], "done", j.get("error"))
        name = self.app.store.get(js["id"])["result"]["timeline"]
        self.assertRegex(name, r"^\d{6}_FLOOD_\d{4}\.fcpxml$")                          # V3 naming
        listed = [x for x in self.c.req("GET", "/api/jobs")[1]["jobs"] if x["id"] == js["id"]][0]
        self.assertEqual(listed["timeline"], name)
        st, body, raw = self.c.req("GET", f"/api/timelines/{name}")
        self.assertEqual(st, 200)
        # the planned length is remembered for QC of the editor's export
        self.assertIsNotNone(self.app.store.planned_for(name))
        root = ET.parse(self.app.timeline_dir() / name).getroot()
        self.assertEqual({c.get("audioRole") for c in root.findall(".//spine/asset-clip")}, {"dialogue"})
        self.assertEqual(root.find("resources/format").get("fieldOrder"), "upper first")
        self.assertIsNotNone(root.find(".//spine/asset-clip/asset-clip"))                # the reference layer

    def test_download_refuses_odd_names_and_strangers(self):
        for bad in ("../q.db", "a.txt", "..%2F..%2Fetc%2Fpasswd", "nope.fcpxml"):
            self.assertIn(self.c.req("GET", f"/api/timelines/{bad}")[0], (404, 400), bad)
        anon = tw.Client(self.port)
        self.assertEqual(anon.req("GET", "/api/timelines/x.fcpxml")[0], 401)

    def test_bad_output_is_refused(self):
        a = self.clip("a.mp4")
        self.assertEqual(self.c.req("POST", "/api/auto", {"mode": "block", "clips": [a], "output": "x"})[0], 400)

    def test_settings_admin_only_validated_and_used_by_new_jobs(self):
        st, body, _ = self.c.req("GET", "/api/settings")
        self.assertEqual((st, body["can_edit"], body["settings"]["shot_min"]), (200, False, 3))
        self.assertEqual(self.c.req("POST", "/api/settings", {"shot_min": 2})[0], 403)
        adm = tw.Client(self.port)
        adm.login("local-admin", "glass-pw")
        for bad in ({"shot_min": 0}, {"shot_min": 9, "shot_max": 4}, {"folder": "/x"}, {"dup_filter": "yes"}, {"qc_watch": True}):
            self.assertEqual(adm.req("POST", "/api/settings", bad)[0], 400, bad)
        self.assertEqual(adm.req("POST", "/api/settings", {"shot_min": 2, "shot_max": 5, "buffer_seconds": 20})[0], 200)
        a = self.clip("a.mp4")
        st, js, _ = self.c.req("POST", "/api/auto", {"mode": "block", "clips": [a], "output": "timeline"})
        cut = self.app.store.get(js["id"])["payload"]["cut"]
        self.assertEqual((cut["shot_min"], cut["shot_max"], cut["buffer_seconds"]), (2, 5, 20))

    def test_qc_is_not_available_without_a_stage_folder(self):
        st, body, _ = self.c.req("GET", "/api/qc")
        self.assertEqual((st, body["available"], body["events"]), (200, False, []))

    def test_screen_has_the_new_panels(self):
        import newsedit_core
        ui = Path(newsedit_core.__file__).parent / "ui"
        html, js = (ui / "index.html").read_text(), (ui / "app.js").read_text()
        for needle in ('id="flow"', 'id="arecBtn"', 'id="aoutput"', 'id="aqueueList"', 'id="qcEvents"', 'id="setForm"'):
            self.assertIn(needle, html)
        for needle in ("/api/qc", "/api/settings", "/api/timelines/"):
            self.assertIn(needle, js)


class WebQc(tw.Env):
    def setUp(self):
        super().setUp()
        self.stage = self.root / "stage"
        self.stage.mkdir()
        self.app.cfg.stage_dir = str(self.stage)
        self.app.watcher = StageWatcher(self.stage, self.cfg.dest, self.cfg.staging, self.app.store.planned_for)
        self.app.apply_settings()
        self.c.login("ed@news.test", "secret-pw")
        self.adm = tw.Client(self.port)
        self.adm.login("local-admin", "glass-pw")

    def test_admin_switches_qc_watch_and_everyone_sees_the_events(self):
        st, q, _ = self.c.req("GET", "/api/qc")
        self.assertEqual((st, q["available"], q["enabled"], q["stage_dir"]), (200, True, False, str(self.stage)))
        self.assertEqual(self.c.req("POST", "/api/settings", {"qc_watch": True})[0], 403)
        self.assertEqual(self.adm.req("POST", "/api/settings", {"qc_watch": True})[0], 200)
        self.assertTrue(self.c.req("GET", "/api/qc")[1]["enabled"])
        self.app.watcher.log("FAIL", "x.mxf", "duration 3s against 9s planned")
        ev = self.c.req("GET", "/api/qc")[1]["events"]
        self.assertEqual((ev[0]["status"], ev[0]["name"]), ("FAIL", "x.mxf"))
        self.assertEqual(self.adm.req("POST", "/api/settings", {"qc_tolerance_seconds": 7})[0], 200)
        self.assertEqual(self.app.watcher.tolerance_seconds, 7.0)


if __name__ == "__main__":
    unittest.main()
