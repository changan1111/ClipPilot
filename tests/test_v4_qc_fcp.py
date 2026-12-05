"""V4 gap fixes brought from V3: "QC one file now" and opening a finished timeline in Final Cut Pro."""
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from newsedit_core import intake
from tests import test_web as tw


class ManualQc(tw.Env):
    def setUp(self):
        self._stage_tmp = tempfile.TemporaryDirectory()
        self.stage = Path(self._stage_tmp.name)
        self.extra = {"stage_dir": str(self.stage)}
        super().setUp()
        self.c.login("ed@news.test", "secret-pw")

    def tearDown(self):
        super().tearDown()
        self._stage_tmp.cleanup()

    def events(self, status, timeout=120):
        end = time.time() + timeout
        while time.time() < end:
            hit = [e for e in self.app.watcher.events if e.status == status]
            if hit:
                return hit
            time.sleep(0.2)
        self.fail(f"no {status} event: {[e.to_dict() for e in self.app.watcher.events]}")

    def test_qc_state_offers_manual_check_and_lists_stage_files(self):
        shutil.copy(self.clip("a.mp4", seconds=3), self.stage / "EXPORT.mp4")
        (self.stage / "notes.txt").write_text("x")
        js = self.c.req("GET", "/api/qc")[1]
        self.assertTrue(js["manual"])
        self.assertEqual([f["name"] for f in js["files"]], ["EXPORT.mp4"])

    def test_file_in_media_folder_is_checked_and_copied_not_moved(self):
        src = self.clip("a.mp4", seconds=4)
        st, js, _ = self.c.req("POST", "/api/qc/file", {"file": src})
        self.assertEqual((st, js["started"]), (202, "a.mp4"))
        self.events("PASS")
        self.assertTrue((Path(self.cfg.dest) / "a.mp4").is_file())
        self.assertTrue(Path(src).is_file())                       # a source clip is never taken away

    def test_export_in_stage_folder_is_moved_to_playout(self):
        shutil.copy(self.clip("b.mp4", seconds=4), self.stage / "EXPORT.mp4")
        st, js, _ = self.c.req("POST", "/api/qc/file", {"file": str(self.stage / "EXPORT.mp4")})
        self.assertEqual(st, 202)
        self.events("PASS")
        self.assertTrue((Path(self.cfg.dest) / "EXPORT.mp4").is_file())
        self.assertFalse((self.stage / "EXPORT.mp4").exists())

    def test_bad_file_fails_and_stays_put(self):
        bad = self.stage / "BAD.mp4"
        bad.write_bytes(b"not a video" * 50)
        self.assertEqual(self.c.req("POST", "/api/qc/file", {"file": str(bad)})[0], 202)
        self.events("FAIL")
        self.assertTrue(bad.exists())
        self.assertEqual(list(Path(self.cfg.dest).iterdir()), [])

    def test_manual_check_works_with_the_watch_switched_off(self):
        self.assertFalse(self.app.watcher.enabled)
        self.c.req("POST", "/api/qc/file", {"file": self.clip("c.mp4", seconds=4)})
        self.events("PASS")

    def test_paths_outside_the_allowed_folders_and_wrong_types_are_refused(self):
        outside = self.root / "outside" / "x.mp4"
        outside.write_bytes(b"x")
        txt = self.root / "media" / "n.txt"
        txt.write_text("x")
        for body in ({"file": str(outside)}, {"file": str(txt)}, {"file": "relative.mp4"}, {"file": ""}, {"file": 5}, {}):
            self.assertEqual(self.c.req("POST", "/api/qc/file", body)[0], 400, body)

    def test_needs_sign_in(self):
        self.assertEqual(tw.Client(self.port).req("POST", "/api/qc/file", {"file": "x.mp4"})[0], 401)


class NoStageFolder(tw.Env):
    def test_refused_when_qc_is_not_configured(self):
        self.c.login("ed@news.test", "secret-pw")
        self.assertEqual(self.c.req("POST", "/api/qc/file", {"file": self.clip("a.mp4", seconds=2)})[0], 400)
        self.assertFalse(self.c.req("GET", "/api/qc")[1]["manual"])


class OpenInFinalCut(tw.Env):
    def setUp(self):
        super().setUp()
        self.c.login("ed@news.test", "secret-pw")
        self.tl = self.app.timeline_dir()
        self.tl.mkdir(parents=True, exist_ok=True)
        (self.tl / "FLOOD_1432.fcpxml").write_text("<fcpxml/>")

    def test_timeline_is_handed_to_the_mac(self):
        with mock.patch.object(intake, "open_file", return_value=True) as op:
            st, js, _ = self.c.req("POST", "/api/timelines/FLOOD_1432.fcpxml/open", {})
        self.assertEqual((st, js["opened"]), (200, "FLOOD_1432.fcpxml"))
        op.assert_called_once_with(self.tl / "FLOOD_1432.fcpxml")

    def test_name_with_a_space_is_found(self):
        (self.tl / "MY STORY_1.fcpxml").write_text("<fcpxml/>")
        with mock.patch.object(intake, "open_file", return_value=True):
            self.assertEqual(self.c.req("POST", "/api/timelines/MY%20STORY_1.fcpxml/open", {})[0], 200)
            self.assertEqual(self.c.req("GET", "/api/timelines/MY%20STORY_1.fcpxml")[0], 200)

    def test_missing_odd_or_traversing_names_are_404(self):
        with mock.patch.object(intake, "open_file", return_value=True) as op:
            for n in ("NOPE.fcpxml", "..%2Fsecret.fcpxml", "x.txt"):
                self.assertEqual(self.c.req("POST", f"/api/timelines/{n}/open", {})[0], 404, n)
        op.assert_not_called()

    def test_not_a_mac_is_a_clear_409(self):
        with mock.patch.object(intake, "open_file", return_value=False):
            self.assertEqual(self.c.req("POST", "/api/timelines/FLOOD_1432.fcpxml/open", {})[0], 409)

    def test_needs_sign_in(self):
        self.assertEqual(tw.Client(self.port).req("POST", "/api/timelines/FLOOD_1432.fcpxml/open", {})[0], 401)


class OpenFromAnotherMachine(tw.Env):
    extra = {"trusted_proxies": ["127.0.0.1"]}

    def test_browser_on_another_machine_is_refused(self):
        self.c.login("ed@news.test", "secret-pw")
        tl = self.app.timeline_dir()
        tl.mkdir(parents=True, exist_ok=True)
        (tl / "A.fcpxml").write_text("<fcpxml/>")
        with mock.patch.object(intake, "open_file", return_value=True) as op:
            far = self.c.req("POST", "/api/timelines/A.fcpxml/open", {}, headers={"X-Forwarded-For": "10.0.0.9"})[0]
            near = self.c.req("POST", "/api/timelines/A.fcpxml/open", {}, headers={"X-Forwarded-For": "127.0.0.1"})[0]
        self.assertEqual((far, near), (403, 200))
        op.assert_called_once()


class OpenFile(unittest.TestCase):
    def test_only_a_mac_opens_files(self):
        with mock.patch.object(intake.sys, "platform", "linux"), mock.patch.object(intake.subprocess, "Popen") as p:
            self.assertFalse(intake.open_file("/x.fcpxml"))
        p.assert_not_called()
        with mock.patch.object(intake.sys, "platform", "darwin"), mock.patch.object(intake.subprocess, "Popen") as p:
            self.assertTrue(intake.open_file("/x.fcpxml"))
        p.assert_called_once_with(["open", "/x.fcpxml"])


if __name__ == "__main__":
    unittest.main()
