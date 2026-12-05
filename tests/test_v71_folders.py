"""V7.1: 'not found in the media folders' now says where ClipPilot looked, and an admin can add a folder from the screen."""
import json
from pathlib import Path

from tests import test_web as tw


class Folders(tw.Env):
    def setUp(self):
        super().setUp()
        self.elsewhere = self.root / "outside" / "CCTV footage"                  # a folder that is NOT a media folder
        self.elsewhere.mkdir(parents=True)
        self.name = "2.12.2026-SLR_NEELAMBUR ACCIDENT CCTV_1796198321.748411.mp4"      # dots and spaces, as on a real newsroom file
        tw.make_programme(self.elsewhere / self.name, seconds=4)

    def admin(self):
        self.c.login("boss@news.test", "boss-pw")

    def find(self):
        return self.c.req("POST", "/api/resolve", {"names": [self.name]})[1]["resolved"][self.name]

    def test_a_clip_outside_the_media_folders_is_not_found_and_the_folders_are_listed(self):
        self.admin()
        self.assertEqual(self.find(), [])
        js = self.c.req("GET", "/api/folders")[1]
        self.assertEqual(js["roots"], [str(self.root / "media")])
        self.assertTrue(js["can_edit"])

    def test_an_admin_adds_the_folder_and_the_clip_is_found_and_usable(self):
        self.admin()
        st, js, _ = self.c.req("POST", "/api/folders", {"path": str(self.elsewhere)})
        self.assertEqual(st, 200, js)
        self.assertIn(str(self.elsewhere.resolve()), js["roots"])
        found = self.find()
        self.assertEqual(len(found), 1)
        st, js, _ = self.c.req("POST", "/api/auto", {"mode": "block", "clips": [found[0]["path"]], "name": "cctv", "output": "plan"})
        self.assertEqual(st, 201, js)

    def test_the_added_folder_is_kept_for_the_next_start(self):
        self.admin()
        self.c.req("POST", "/api/folders", {"path": str(self.elsewhere)})
        self.assertEqual(self.app.added_roots(), [str(self.elsewhere.resolve())])
        self.assertEqual(json.loads(self.app._roots_file().read_text()), [str(self.elsewhere.resolve())])
        self.cfg.media_roots.clear()                                            # a restart: the settings file lists only its own folders
        self.cfg.media_roots.append(str(self.root / "media"))
        from newsedit_core.web import App
        again = App(self.cfg, self.app.store, self.app.auth, None)
        self.assertIn(str(self.elsewhere.resolve()), again.cfg.media_roots)

    def test_an_editor_cannot_add_a_folder(self):
        self.c.login("ed@news.test", "secret-pw")
        st, js, _ = self.c.req("POST", "/api/folders", {"path": str(self.elsewhere)})
        self.assertEqual(st, 403)
        self.assertFalse(self.c.req("GET", "/api/folders")[1]["can_edit"])

    def test_unsafe_or_missing_folders_are_refused(self):
        self.admin()
        (self.root / "data" / "cache").mkdir(parents=True)
        (self.root / "certs").mkdir()
        self.cfg.db = str(self.root / "data" / "q.db")                           # the layout of a real install
        self.cfg.cert_dir = str(self.root / "certs")
        for path, msg in ((str(self.root / "nope"), "not found"), ("/", "not a whole drive"), ("", "not found"),
                          (str(self.root / "data"), "own data"), (str(self.root / "data" / "cache"), "own data"),
                          (str(self.root / "certs"), "own data")):
            st, js, _ = self.c.req("POST", "/api/folders", {"path": path})
            self.assertEqual(st, 400, (path, js))
            self.assertIn(msg, js["error"])

    def test_only_added_folders_can_be_removed(self):
        self.admin()
        self.c.req("POST", "/api/folders", {"path": str(self.elsewhere)})
        self.assertEqual(self.c.req("POST", "/api/folders/remove", {"path": str(self.root / "media")})[0], 400)
        st, js, _ = self.c.req("POST", "/api/folders/remove", {"path": str(self.elsewhere.resolve())})
        self.assertEqual(st, 200)
        self.assertEqual(self.find(), [])

    def test_the_screen_tells_the_person_where_clippilot_looked(self):
        js = (Path(__file__).resolve().parent.parent / "newsedit_core" / "ui" / "simple.js").read_text()
        self.assertIn("not found in the folders ClipPilot looks in", js)
        self.assertIn("/api/folders", js)
        self.assertNotIn("not found in the media folders", js)


if __name__ == "__main__":
    import unittest
    unittest.main()
