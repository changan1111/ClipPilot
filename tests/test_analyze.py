import tempfile
import unittest
from pathlib import Path

from newsedit_core import analyze, conform, sync_clips
from tests.golden import make_golden, make_multicut


class AnalyzeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(cls._tmp.name)
        cls.clips = make_golden(root / "clips")
        make_multicut(root / "clips" / "multicut.mp4")
        cls.cache = root / "cache"
        cls.multi = conform(root / "clips" / "multicut.mp4", cls.cache)
        cls.flash = conform(cls.clips["cfr25"], cls.cache)
        cls.vfr = conform(cls.clips["vfr_phone"], cls.cache)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_scene_cuts_are_found_on_the_exact_frame(self):
        a = analyze(self.multi)
        starts = [s["start_frame"] for s in a["scenes"]]
        self.assertEqual(starts, [0, 25, 62])
        self.assertEqual(a["scenes"][-1]["end_frame"], a["total_frames"])
        self.assertEqual(a["scenes"][1]["start_tc"], "00:00:01:00")

    def test_thumbnails_written(self):
        a = analyze(self.multi)
        for s in a["scenes"]:
            self.assertTrue((self.multi.directory / s["thumbnail"]).is_file())

    def test_black_and_silence_found(self):
        a = analyze(self.flash)
        self.assertEqual(len(a["black"]), 1)
        self.assertEqual(a["black"][0]["start_frame"], 0)
        self.assertAlmostEqual(a["black"][0]["end_frame"], 30, delta=1)     # 1.2 s
        self.assertEqual(len(a["silence"]), 1)
        self.assertAlmostEqual(a["silence"][0]["end_frame"], 30, delta=1)
        self.assertEqual([s["start_frame"] for s in a["scenes"]], [0, 30])  # black to white cut

    def test_results_are_cached(self):
        analyze(self.multi)
        self.assertTrue(analyze(self.multi)["cache_hit"])

    def test_sync_between_conformed_clips(self):
        # Same programme, one clip a variable-rate phone copy: they should line up at lag 0.
        r = sync_clips(self.flash, self.vfr, max_lag_s=2)
        self.assertEqual(r.lag_frames, 0)
        self.assertLess(abs(r.lag_seconds), 0.04)


if __name__ == "__main__":
    unittest.main()
