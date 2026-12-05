"""V4: V3's "wide shot every N seconds" rule on top of Core's multicam rules."""
import unittest

from newsedit_core import Decision, MultiCamError, ShotRules
from newsedit_core.multicam_rules import wide_every
from tests.test_multicam_rules import fake, tiles

RULES = ShotRules(min_seconds=2, max_seconds=12, wide="C")


def cams(res):
    return [(d.in_frame, d.out_frame, d.camera) for d in res.decisions]


class WideEveryTests(unittest.TestCase):
    def test_wide_shot_after_every_n_seconds_of_close_shots(self):
        mc, lo, hi = fake(), 30, 680                          # 26 s on camera A only
        res = wide_every(mc, [Decision(lo, hi, "A", "auto")], lo, 8, 4, RULES)
        tiles(self, res.decisions, lo, hi)
        wides = [d for d in res.decisions if d.camera == "C"]
        self.assertGreaterEqual(len(wides), 2)
        self.assertEqual(wides[0].in_frame, lo + 8 * 25)      # first wide exactly 8 s in
        self.assertEqual(wides[0].length, 4 * 25)

    def test_runs_of_close_shots_across_cuts_count_together(self):
        mc, lo, hi = fake(), 30, 430
        dec = [Decision(30, 130, "A", "auto"), Decision(130, 230, "B", "auto"), Decision(230, 430, "A", "auto")]
        res = wide_every(mc, dec, lo, 6, 3, RULES)
        tiles(self, res.decisions, lo, hi)
        self.assertEqual(res.decisions[0].camera, "A")
        first_wide = next(d for d in res.decisions if d.camera == "C")
        self.assertEqual(first_wide.in_frame, 30 + 6 * 25)

    def test_off_when_zero(self):
        mc = fake()
        dec = [Decision(30, 430, "A", "auto")]
        self.assertEqual(cams(wide_every(mc, dec, 30, 0, 4, RULES)), [(30, 430, "A")])

    def test_shot_limits_hold(self):
        mc, lo, hi = fake(), 30, 530
        res = wide_every(mc, [Decision(lo, hi, "A", "auto")], lo, 9, 4, RULES)
        for d in res.decisions:
            self.assertGreaterEqual(d.length, 2 * 25)
            self.assertLessEqual(d.length, 12 * 25)

    def test_existing_wide_shot_resets_the_clock(self):
        mc, lo = fake(), 30
        dec = [Decision(30, 130, "A", "auto"), Decision(130, 230, "C", "auto"), Decision(230, 430, "A", "auto")]
        res = wide_every(mc, dec, lo, 6, 3, RULES)
        later = [d for d in res.decisions if d.camera == "C" and d.in_frame > 130]
        self.assertTrue(later and later[0].in_frame >= 230 + 6 * 25)

    def test_wide_not_placed_where_it_has_no_picture(self):
        mc = fake()
        mc.sources["C"].offset_samples = -900 * 48000 // 25    # C only has picture far later
        res = wide_every(mc, [Decision(30, 430, "A", "auto")], 30, 6, 3, RULES)
        self.assertTrue(all(d.camera == "A" for d in res.decisions))
        self.assertTrue(res.notes)

    def test_needs_a_wide_camera(self):
        with self.assertRaises(MultiCamError):
            wide_every(fake(), [Decision(30, 430, "A", "auto")], 30, 6, 3, ShotRules())


class WideSafetyRuleTests(unittest.TestCase):
    """Interview: audio-follow must not leave the wide camera on screen for most of the programme."""

    def test_silent_close_cameras_fall_back_to_a_rotation(self):
        import shutil
        import subprocess
        import tempfile
        from pathlib import Path
        from newsedit_core.interview import plan_interview, WIDE_SHARE_LIMIT
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg needed")
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for name, colour, audio in (("A", "blue", "anullsrc=r=48000:cl=stereo"), ("B", "red", "anullsrc=r=48000:cl=stereo"),
                                        ("C", "green", "anoisesrc=d=24:c=pink:r=48000:a=0.3")):
                subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=c={colour}:s=640x360:r=25:d=24",
                                "-f", "lavfi", "-i", audio, "-t", "24", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                                str(d / f"cam{name}.mp4")], check=True)
            edl, info = plan_interview("t", [str(d / f"cam{n}.mp4") for n in "ABC"], d / "cache", wide=2, insync=True)
            self.assertEqual(info["mode"], "pattern")
            self.assertTrue(any("rotation" in n for n in info["notes"]))
            share = sum(s.out_frame - s.in_frame for s in edl.segments if s.source.endswith("camC")) / edl.total_frames
            self.assertLessEqual(share, WIDE_SHARE_LIMIT)
            self.assertGreaterEqual(len({s.source for s in edl.segments}), 3)


if __name__ == "__main__":
    unittest.main()
