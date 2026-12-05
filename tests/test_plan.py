import json
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from newsedit_core.plan import (EDL, PlanError, Segment, invert_ranges, merge_ranges,
                                merge_touching, parse_keep_ranges, scene_ranges)
from newsedit_core.timebase import FrameRate

FR = FrameRate.parse(25)


class ParseRanges(unittest.TestCase):
    def test_all_formats(self):
        got = parse_keep_ranges("00:00:02:00-00:00:09:12, 15s-20s\nf300 to f400", FR)
        self.assertEqual(got, [(50, 237), (375, 500), (300, 400)])

    def test_drop_frame_timecode_is_not_confused_with_separators(self):
        ntsc = FrameRate.parse("29.97")
        a, b = parse_keep_ranges("00:01:00;02-00:01:10;00", ntsc)[0]
        self.assertEqual(a, 1800)
        self.assertEqual(ntsc.format_timecode(b), "00:01:10;00")

    def test_errors(self):
        for bad in ("", "12", "10s", "5s-2s", "abc-def", "00:00:01:30-00:00:02:00", "-3s-5s"):
            with self.assertRaises(PlanError, msg=bad):
                parse_keep_ranges(bad, FR)

    def test_error_message_says_how_to_fix(self):
        with self.assertRaises(PlanError) as cm:
            parse_keep_ranges("12-20", FR)
        self.assertIn("timecode", str(cm.exception))


class RangeMath(unittest.TestCase):
    def test_merge(self):
        self.assertEqual(merge_ranges([(30, 40), (0, 10), (10, 15), (12, 20)]), [(0, 20), (30, 40)])

    def test_invert(self):
        self.assertEqual(invert_ranges([(10, 20), (15, 30)], 100), [(0, 10), (30, 100)])
        self.assertEqual(invert_ranges([(0, 100)], 100), [])
        self.assertEqual(invert_ranges([], 50), [(0, 50)])
        self.assertEqual(invert_ranges([(90, 200)], 100), [(0, 90)])

    def test_keep_plus_cut_cover_everything_once(self):
        cuts = [(5, 9), (20, 33), (60, 61)]
        keep = invert_ranges(cuts, 80)
        kept = sum(b - a for a, b in keep)
        self.assertEqual(kept + sum(b - a for a, b in merge_ranges(cuts)), 80)

    def test_scene_ranges(self):
        a = {"scenes": [{"start_frame": 0, "end_frame": 25}, {"start_frame": 25, "end_frame": 62},
                        {"start_frame": 62, "end_frame": 100}]}
        self.assertEqual(scene_ranges(a, [0, 1]), [(0, 62)])
        self.assertEqual(scene_ranges(a, [2]), [(62, 100)])
        with self.assertRaises(PlanError):
            scene_ranges(a, [3])


def make_edl():
    e = EDL("test", Fraction(25), {"A": {"key": "k", "path": "/x"}, "B": {"key": "k2", "path": "/y"}})
    return e


class EdlTests(unittest.TestCase):
    def test_total_and_roundtrip(self):
        e = make_edl()
        e.add_ranges("A", [(10, 35), (50, 60)], total_frames=120)
        e.add_ranges("B", [(0, 5)], total_frames=120)
        self.assertEqual(e.total_frames, 40)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "e.json"
            e.save(path)
            back = EDL.load(path)
            self.assertEqual(back.to_dict(), e.to_dict())
            self.assertEqual(list(Path(d).iterdir()), [path])      # no temp files left

    def test_out_of_range_rejected_or_clamped(self):
        e = make_edl()
        with self.assertRaises(PlanError):
            e.add_ranges("A", [(100, 130)], total_frames=120)
        e.add_ranges("A", [(100, 130)], total_frames=120, clamp=True)
        self.assertEqual(e.segments[0].out_frame, 120)

    def test_unknown_source(self):
        with self.assertRaises(PlanError):
            make_edl().add_ranges("Z", [(0, 5)])

    def test_validate(self):
        e = make_edl()
        with self.assertRaises(PlanError):
            e.validate()                                             # empty
        e.segments = [Segment("A", 0, 50)]
        with self.assertRaises(PlanError):
            e.validate({"A": 40})                                    # beyond the clip
        e.segments = [Segment("A", 0, 10), Segment("A", 10, 20)]
        with self.assertRaises(PlanError):
            e.validate({"A": 100})                                   # should be merged
        e.segments = merge_touching(e.segments)
        e.validate({"A": 100})
        self.assertEqual(e.segments, [Segment("A", 0, 20)])

    def test_audio_shift_bounds(self):
        e = make_edl()
        e.segments = [Segment("A", 0, 25, audio_shift_samples=-100)]
        with self.assertRaises(PlanError):
            e.validate({"A": 100}, {"A": 192000})
        e.segments = [Segment("A", 25, 50, audio_shift_samples=-100)]
        e.validate({"A": 100}, {"A": 192000})

    def test_damaged_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.json"
            p.write_text("{not json")
            with self.assertRaises(PlanError):
                EDL.load(p)
            p.write_text(json.dumps({"version": 99}))
            with self.assertRaises(PlanError):
                EDL.load(p)
            with self.assertRaises(PlanError):
                EDL.load(Path(d) / "missing.json")


class Samples(unittest.TestCase):
    def test_25fps_is_whole_samples(self):
        self.assertEqual(FR.frames_to_samples(1, 48000), 1920)

    def test_ntsc_never_drifts(self):
        n = FrameRate.parse("29.97")
        self.assertEqual(n.frames_to_samples(30000, 48000), 48048000)
        lens = [n.frames_to_samples(i + 1, 48000) - n.frames_to_samples(i, 48000) for i in range(3000)]
        self.assertTrue(set(lens) <= {1601, 1602})


if __name__ == "__main__":
    unittest.main()
