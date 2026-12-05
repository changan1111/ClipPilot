import unittest
from fractions import Fraction

from newsedit_core.timebase import FrameRate, parse_rate


class ParseRate(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(parse_rate(25), Fraction(25))
        self.assertEqual(parse_rate("25/1"), Fraction(25))
        self.assertEqual(parse_rate("29.97"), Fraction(30000, 1001))
        self.assertEqual(parse_rate("30000/1001"), Fraction(30000, 1001))

    def test_rejects_bad(self):
        for bad in ("0/0", "abc", 0, -25, "1/0"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                parse_rate(bad)


class Conversions(unittest.TestCase):
    fr = FrameRate.parse(25)

    def test_exact_frames(self):
        self.assertEqual(self.fr.frames_to_seconds(3), Fraction(3, 25))
        self.assertEqual(self.fr.seconds_to_frames("0.12"), 3)
        self.assertEqual(self.fr.seconds_to_frames(0.12), 3)   # float input stays exact

    def test_rounding_modes(self):
        self.assertEqual(self.fr.seconds_to_frames("0.02", "round"), 1)   # half up
        self.assertEqual(self.fr.seconds_to_frames("0.059", "floor"), 1)
        self.assertEqual(self.fr.seconds_to_frames("0.041", "ceil"), 2)

    def test_snap_is_idempotent_and_on_grid(self):
        for t in ("0.013", "1.2", "59.999", "3600.0001"):
            s = self.fr.snap(t)
            self.assertEqual(self.fr.snap(s), s)
            self.assertEqual((s * 25).denominator, 1)

    def test_no_drift_over_a_day(self):
        n = 25 * 3600 * 24
        self.assertEqual(self.fr.seconds_to_frames(self.fr.frames_to_seconds(n)), n)

    def test_ntsc_exact(self):
        fr = FrameRate.parse("29.97")
        self.assertEqual(fr.frames_to_seconds(30000), Fraction(1001))   # 30000 frames = 1001 s


class Timecode(unittest.TestCase):
    def test_25_non_drop(self):
        fr = FrameRate.parse(25)
        self.assertEqual(fr.format_timecode(90), "00:00:03:15")
        self.assertEqual(fr.format_timecode(25 * 3600), "01:00:00:00")
        with self.assertRaises(ValueError):
            fr.format_timecode(10, drop_frame=True)

    def test_drop_frame_known_values(self):
        fr = FrameRate.parse("29.97")
        for frames, tc in ((1799, "00:00:59;29"), (1800, "00:01:00;02"),
                           (17982, "00:10:00;00"), (17981, "00:09:59;29"),
                           (107892, "01:00:00;00")):
            self.assertEqual(fr.format_timecode(frames), tc, frames)

    def test_roundtrip_all_rates(self):
        for rate in (25, "29.97", "59.94", 50, 24, 30):
            fr = FrameRate.parse(rate)
            for n in list(range(0, 40000, 7)) + [107891, 107892, 107893, 431568]:
                tc = fr.format_timecode(n)
                self.assertEqual(fr.parse_timecode(tc), n, (rate, n, tc))

    def test_drop_frame_every_frame_unique(self):
        fr = FrameRate.parse("29.97")
        seen = {fr.format_timecode(n) for n in range(0, 120000)}
        self.assertEqual(len(seen), 120000)

    def test_bad_timecodes(self):
        fr = FrameRate.parse("29.97")
        for bad in ("00:01:00;00", "00:01:00;01", "1:2:3", "00:00:00:30", "xx:00:00:00"):
            with self.assertRaises(ValueError, msg=bad):
                fr.parse_timecode(bad)


if __name__ == "__main__":
    unittest.main()
