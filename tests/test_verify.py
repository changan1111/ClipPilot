import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from newsedit_core import VerifyProfile, verify
from newsedit_core.verify import parse_astats, parse_intervals, parse_loudness
from tests.golden import make_golden, make_programme


def names(res, status):
    return {c.name for c in res.checks if c.status == status}


class ParserTests(unittest.TestCase):
    def test_loudness_summary(self):
        text = ("[Parsed_ebur128_0 @ 0x1] [info] Summary:\n\n  Integrated loudness:\n    I:         -23.4 LUFS\n"
                "    Threshold: -33.4 LUFS\n\n  Loudness range:\n    LRA:         6.5 LU\n    Threshold: -43.4 LUFS\n"
                "\n  True peak:\n    Peak:       -2.1 dBFS\n")
        self.assertEqual(parse_loudness(text), {"integrated_lufs": -23.4, "loudness_range": 6.5, "true_peak_db": -2.1})
        self.assertIsNone(parse_loudness("nothing here"))

    def test_silent_input_reads_minus_inf(self):
        text = "Summary:\n    I:         -70.0 LUFS\n    LRA:         0.0 LU\n  True peak:\n    Peak:       -inf dBFS\n"
        self.assertEqual(parse_loudness(text)["true_peak_db"], float("-inf"))

    def test_intervals_and_open_ended_silence(self):
        self.assertEqual(parse_intervals("silence_start: 1.5\nsilence_end: 2.5 | d\nsilence_start: 8", "silence", 10.0),
                         [(1.5, 2.5), (8.0, 10.0)])
        self.assertEqual(parse_intervals("black_start:0 black_end:1.2 black_duration:1.2", "black", 0), [(0.0, 1.2)])

    def test_astats_overall(self):
        text = "[a] [info] Overall\n[a] [info] Peak level dB: -0.50\n[a] [info] Peak count: 7.000000\n"
        self.assertEqual(parse_astats(text), {"sample_peak_db": -0.5, "peak_count": 7})


class VerifyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        r = cls.root
        make_programme(r / "good.mp4")
        make_programme(r / "loud.mp4", amp=0.5)
        make_programme(r / "gap.mp4", gap=(1, 5))
        make_programme(r / "black.mp4", black=(1, 4))
        make_programme(r / "clip.mov", pcm=True, clip=True)
        cls.golden = make_golden(r / "golden")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_good_file_passes_every_check(self):
        res = verify(self.root / "good.mp4", expected_frames=150)
        self.assertTrue(res.passed, res.report())
        self.assertEqual(res.warnings, [])
        self.assertAlmostEqual(res.metrics["integrated_lufs"], -23.0, delta=1.0)
        self.assertEqual(res.metrics["frames"], 150)

    def test_length_against_plan(self):
        res = verify(self.root / "good.mp4", expected_frames=149)
        self.assertEqual(names(res, "fail"), {"length"})
        self.assertIn("+1", res.failures[0].detail)

    def test_loud_file_fails_loudness_only(self):
        res = verify(self.root / "loud.mp4")
        self.assertEqual(names(res, "fail"), {"loudness"})

    def test_loudness_can_be_warn_only(self):
        res = verify(self.root / "loud.mp4", rules=replace(VerifyProfile(), loudness_severity="warn"))
        self.assertTrue(res.passed)
        self.assertEqual(names(res, "warn"), {"loudness"})

    def test_target_is_configurable(self):
        res = verify(self.root / "loud.mp4", rules=replace(VerifyProfile(), target_lufs=-6.0, max_true_peak_db=-1.0))
        self.assertTrue(res.passed, res.report())

    def test_dead_air_is_found_with_timecode(self):
        res = verify(self.root / "gap.mp4")
        self.assertEqual(names(res, "fail"), {"silence"})
        self.assertIn("00:00:01:00 to 00:00:05:00", res.failures[0].detail)

    def test_black_frames_are_found(self):
        res = verify(self.root / "black.mp4")
        self.assertEqual(names(res, "fail"), {"black"})
        self.assertIn("00:00:01:00", res.failures[0].detail)

    def test_clipping_is_found(self):
        res = verify(self.root / "clip.mov")
        self.assertIn("clipping", names(res, "fail"))

    def test_wrong_frame_rate_and_sample_rate(self):
        res = verify(self.golden["ntsc2997"])
        self.assertIn("structure", names(res, "fail"))

    def test_no_audio_fails(self):
        res = verify(self.golden["video_only"])
        self.assertIn("structure", names(res, "fail"))

    def test_garbage_and_truncated_files_fail_without_raising(self):
        for key in ("garbage", "truncated"):
            res = verify(self.golden[key])
            self.assertFalse(res.passed, key)

    def test_missing_file_fails_without_raising(self):
        self.assertFalse(verify(self.root / "nope.mp4").passed)

    def test_report_text(self):
        text = verify(self.root / "gap.mp4").report("gap.mp4")
        self.assertIn("Verification: FAILED", text)
        self.assertIn("[FAIL] silence", text)


if __name__ == "__main__":
    unittest.main()
