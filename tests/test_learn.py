import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from newsedit_core import learn
from tests import test_web as tw


def make(path: Path, parts):
    args, fil = [], ""
    for i, (col, d) in enumerate(parts):
        args += ["-f", "lavfi", "-i", f"color=c={col}:s=320x180:r=25:d={d}"]
        fil += f"[{i}:v]"
    cmd = ["ffmpeg", "-v", "error", "-y", *args, "-f", "lavfi", "-i", "sine=f=440:d=20", "-filter_complex",
           f"{fil}concat=n={len(parts)}:v=1:a=0[v]", "-map", "[v]", "-map", f"{len(parts)}:a", "-c:v", "libx264", "-preset", "ultrafast",
           "-shortest", str(path)]
    subprocess.run(cmd, check=True)


class ParseTests(unittest.TestCase):
    def test_cuts_to_shots_drops_flashes(self):
        self.assertEqual(learn.cuts_to_shots([5.0, 5.1, 9.0], 12.0), [(0.0, 5.0), (5.0, 9.0), (9.0, 12.0)])

    def test_cut_at_the_very_end_is_ignored(self):
        self.assertEqual(learn.cuts_to_shots([11.9], 12.0), [(0.0, 12.0)])

    def test_scene_times(self):
        self.assertEqual(learn.parse_scene_times("x pts_time:1.5 y\n pts_time:4 z"), [1.5, 4.0])

    def test_audio_parse(self):
        err = "silence_duration: 2.0\nsilence_duration: 1.0\nSummary:\n  Integrated loudness:\n    I:         -22.5 LUFS\n  Loudness range:\n    LRA:         6.0 LU\n"
        self.assertEqual(learn.parse_audio(err, 30.0), {"lufs": -22.5, "lra": 6.0, "silence_share": 0.1})

    def test_story_and_editor(self):
        self.assertEqual(learn.story_and_editor(Path("interview/ravi__x.mp4")), ("interview", "ravi"))
        self.assertEqual(learn.story_and_editor(Path("x.mp4")), ("all", None))


class ScanTests(unittest.TestCase):
    def test_scan_resume_report(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "pkg").mkdir()
            make(root / "pkg" / "ed1__a.mp4", [("black", 4), ("white", 3), ("black", 5)])
            make(root / "pkg" / "b.mp4", [("white", 6), ("black", 6)])
            (root / "pkg" / "bad.mp4").write_text("not a video")
            r = learn.scan(root, workers=2, with_sizes=False, out=open(root / "log.txt", "w"))
            self.assertEqual((r["ok"], r["failed"]), (2, 1))
            again = learn.scan(root, workers=2, with_sizes=False, out=open(root / "log.txt", "w"))
            self.assertEqual((again["ok"], again["failed"]), (0, 0))              # nothing is read twice
            p = learn.report(root)
            self.assertEqual(p["videos_read"], 2)
            self.assertEqual(p["videos_failed"], 1)
            st = p["by_story"]["pkg"]
            self.assertAlmostEqual(st["shot_length_s"]["median"], 5.0, delta=0.6)
            self.assertAlmostEqual(st["opener_s"]["median"], 5.0, delta=0.6)
            self.assertTrue((root / "PATTERNS.md").exists())
            self.assertIn("pkg", (root / "PATTERNS.md").read_text())
            json.loads((root / "_learning" / "patterns.json").read_text())

    def test_a_half_written_last_line_does_not_break_the_next_run(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / learn.STATE_DIR).mkdir()
            (root / learn.STATE_DIR / learn.RECORDS).write_text('{"schema": 1, "key": "a|1|1", "file": "a.mp4"}\n{"schema": 1, "ke')
            self.assertEqual(len(learn.load_records(root)), 1)


def fake(opener, shots, dur=60.0, lufs=-23.0):
    n = len(shots)
    return {"duration": dur, "shots": n, "shot_lengths": shots, "opener_s": opener, "lufs": lufs, "sizes": [None] * n}


class FeedbackTests(unittest.TestCase):
    def test_match_final(self):
        a = Path("x/Flood Story.mp4")
        self.assertEqual(learn.match_final(a, [Path("f/flood_story.mov")]), Path("f/flood_story.mov"))
        self.assertEqual(learn.match_final(a, [Path("f/flood_story_FINAL.mp4")]), Path("f/flood_story_FINAL.mp4"))
        self.assertIsNone(learn.match_final(a, [Path("f/flood_story_v1.mp4"), Path("f/flood_story_v2.mp4")]))   # two possible: not guessed
        self.assertIsNone(learn.match_final(a, [Path("f/other.mp4")]))

    def pairs(self, n, opener_change):
        return [{"story": "pkg", "clippilot": fake(4.0, [4.0, 5.0, 6.0, 5.0]), "final": fake(4.0 + opener_change, [4.0 + opener_change, 5.0, 6.0, 5.0])}
                for _ in range(n)]

    def test_a_steady_change_becomes_a_habit(self):
        s = learn.build_suggestions(self.pairs(12, 1.5))
        self.assertTrue(any("Opener" in h and "longer" in h for h in s["all"]["habits"]))

    def test_too_few_pairs_make_no_suggestion(self):
        s = learn.build_suggestions(self.pairs(5, 1.5))
        self.assertEqual(s["all"]["habits"], [])
        self.assertIn("fewer than", learn.render_suggestions(s))

    def test_mixed_changes_are_not_a_habit(self):
        ps = self.pairs(6, 1.5) + self.pairs(6, -1.5)
        self.assertEqual(learn.build_suggestions(ps)["all"]["habits"], [])

    def test_feedback_reads_a_pair_once_and_reports_unmatched(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for sub in ("feedback/clippilot/pkg", "feedback/final/pkg"):
                (root / sub).mkdir(parents=True)
            make(root / "feedback/clippilot/pkg/flood.mp4", [("black", 4), ("white", 4), ("black", 4)])
            make(root / "feedback/final/pkg/flood_final.mp4", [("black", 6), ("white", 4), ("black", 4)])
            make(root / "feedback/final/pkg/lonely.mp4", [("black", 6), ("white", 4)])
            r = learn.feedback(root, with_sizes=False, out=open(root / "l.txt", "w"))
            self.assertEqual((r["new"], r["unmatched"]), (1, ["pkg/lonely.mp4"]))
            r2 = learn.feedback(root, with_sizes=False, out=open(root / "l.txt", "w"))
            self.assertEqual((r2["new"], r2["already"]), (0, 1))
            s = learn.suggest(root)
            self.assertEqual(s["pairs"], 1)
            self.assertGreater(s["by_story"]["pkg"]["changes"]["opener_s"]["median"], 1.0)
            self.assertTrue((root / "SUGGESTIONS.md").exists())

    def test_scan_uses_best_videos_and_never_the_feedback_folder(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "best_videos" / "pkg").mkdir(parents=True)
            (root / "feedback" / "final").mkdir(parents=True)
            make(root / "best_videos" / "pkg" / "a.mp4", [("black", 4), ("white", 4)])
            make(root / "feedback" / "final" / "z.mp4", [("black", 4), ("white", 4)])
            r = learn.scan(root, workers=1, with_sizes=False, out=open(root / "l.txt", "w"))
            self.assertEqual(r["ok"], 1)
            self.assertEqual(learn.report(root)["by_story"].keys(), {"pkg"})


class AppliedTests(unittest.TestCase):
    def recs(self, n, lens, story="pkg"):
        return [{"schema": 1, "key": f"k{i}", "file": f"{story}/{i}.mp4", "story": story, "editor": None, "duration": 60.0,
                 "shots": len(lens), "shot_lengths": lens, "opener_s": lens[0], "sizes": [None] * len(lens), "lufs": -23.0, "lra": 5.0,
                 "silence_share": 0.1} for i in range(n)]

    def test_best_videos_set_the_pieces_when_there_are_enough(self):
        a = learn.build_applied(self.recs(150, [3.0, 4.0, 5.0, 6.0, 7.0]), [])
        self.assertEqual((a["stories"]["pkg"]["shot_min"], a["stories"]["pkg"]["shot_max"]), (4, 6))
        self.assertEqual(a["stories"]["pkg"]["source"], "best videos")

    def test_too_few_best_videos_apply_nothing(self):
        a = learn.build_applied(self.recs(20, [3.0, 4.0, 5.0]), [])
        self.assertIsNone(a["stories"]["pkg"])
        self.assertIsNone(a["all"])

    def test_values_stay_inside_the_limits(self):
        a = learn.build_applied(self.recs(150, [0.6, 0.7, 40.0, 50.0]), [])
        v = a["stories"]["pkg"]
        self.assertGreaterEqual(v["shot_min"], 2)
        self.assertLessEqual(v["shot_max"], 20)
        self.assertGreater(v["shot_max"], v["shot_min"])

    def test_enough_finals_take_over_from_the_best_videos(self):
        pairs = [{"story": "pkg", "date": "2026-12-01", "clippilot": fake(4.0, [4.0, 5.0]), "final": fake(8.0, [8.0, 9.0, 10.0, 8.0])} for _ in range(35)]
        a = learn.build_applied(self.recs(150, [3.0, 4.0, 5.0, 6.0, 7.0]), pairs)
        self.assertEqual(a["stories"]["pkg"]["source"], "editors' finals")
        self.assertGreaterEqual(a["stories"]["pkg"]["shot_min"], 8)

    def test_learned_cut_reads_the_file_and_never_raises(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertIsNone(learn.learned_cut(root, "pkg"))                      # nothing there
            (root / learn.STATE_DIR).mkdir()
            (root / learn.STATE_DIR / learn.APPLIED).write_text("{broken")
            self.assertIsNone(learn.learned_cut(root, "pkg"))                      # damaged file
            (root / learn.STATE_DIR / learn.APPLIED).write_text(json.dumps(
                {"stories": {"pkg": {"shot_min": 4, "shot_max": 6}}, "all": {"shot_min": 3, "shot_max": 5}}))
            self.assertEqual(learn.learned_cut(root, "pkg")["shot_max"], 6)
            self.assertEqual(learn.learned_cut(root, "other")["shot_max"], 5)      # falls back to all
            self.assertEqual(learn.learned_cut(root)["shot_min"], 3)


class LearnedSettingsWebTests(tw.Env):
    apply_learning = True

    def setUp(self):
        self._lf = tempfile.TemporaryDirectory()
        lf = Path(self._lf.name)
        (lf / learn.STATE_DIR).mkdir()
        (lf / learn.STATE_DIR / learn.APPLIED).write_text(json.dumps({"stories": {}, "all": {"shot_min": 4, "shot_max": 6, "source": "best videos", "videos": 500}}))
        self.extra = {"learning_folder": str(lf), "learning_apply": self.apply_learning}
        super().setUp()
        self.adm = tw.Client(self.port)
        self.adm.login("local-admin", "glass-pw")

    def tearDown(self):
        super().tearDown()
        self._lf.cleanup()

    def test_learned_numbers_are_used_and_an_admin_choice_wins(self):
        st, body, _ = self.adm.req("GET", "/api/settings")
        self.assertEqual((body["settings"]["shot_min"], body["settings"]["shot_max"]), (4, 6))
        self.assertEqual(body["learned"]["shot_max"], 6)
        # saving the form with the learned numbers as shown is not a choice: they stay learned
        self.assertEqual(self.adm.req("POST", "/api/settings", {"shot_min": 4, "shot_max": 6, "buffer_seconds": 20})[0], 200)
        self.assertNotIn("shot_min", self.app.store.get_settings())
        a = self.clip("a.mp4")
        st, js, _ = self.adm.req("POST", "/api/auto", {"mode": "block", "clips": [a], "output": "timeline"})
        cut = self.app.store.get(js["id"])["payload"]["cut"]
        self.assertEqual((cut["shot_min"], cut["shot_max"], cut["buffer_seconds"]), (4, 6, 20))
        # a number typed by an admin wins over what was learned
        self.assertEqual(self.adm.req("POST", "/api/settings", {"shot_min": 2})[0], 200)
        self.assertEqual(self.app.store.get_settings()["shot_min"], 2)
        st, body, _ = self.adm.req("GET", "/api/settings")
        self.assertEqual((body["settings"]["shot_min"], body["settings"]["shot_max"]), (2, 6))


class LearningOffWebTests(LearnedSettingsWebTests):
    apply_learning = False

    def test_learned_numbers_are_used_and_an_admin_choice_wins(self):
        st, body, _ = self.adm.req("GET", "/api/settings")
        self.assertEqual((body["settings"]["shot_min"], body["settings"]["shot_max"]), (3, 4))      # learning_apply false: the old defaults
        self.assertEqual(body["learned"], {})


if __name__ == "__main__":
    unittest.main()
