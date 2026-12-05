import hashlib
import json
import subprocess
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from newsedit_core import EDL, PlanError, conform, analyze
from newsedit_core.__main__ import main
from newsedit_core.autocut import (CutConfig, Material, material_from, parse_duration, plan_auto_shots, plan_block_split,
                                   plan_edl, plan_story_order)

FPS = Fraction(25)


def mat(src, shots_seconds):
    """A clip made of consecutive shots with the given lengths in seconds."""
    scenes, f = [], 0
    for s in shots_seconds:
        scenes.append((f, f + int(s * 25)))
        f += int(s * 25)
    return Material(src, FPS, f, scenes)


def fake_probe(table=None):
    """Every shot gets its own fingerprint, normal brightness, sharp - unless the table says otherwise (by clip, start second)."""
    table = table or {}

    def probe(m, s, e):
        key = (m.source, round(s))
        if key in table:
            return table[key]
        sig = int.from_bytes(hashlib.sha256(f"{m.source}|{round(s)}".encode()).digest()[:8], "big")
        return (sig, 120.0, 20.0)
    return probe


def secs(plan):
    return plan.frames / 25


def covered(plan):
    """Every segment must be a real range inside its clip, no two overlapping."""
    by = {}
    for s in plan.segments:
        by.setdefault(s.source, []).append((s.in_frame, s.out_frame))
    for rs in by.values():
        rs.sort()
        for (a, b), (c, d) in zip(rs, rs[1:]):
            assert b <= c, "overlap: a spot was used twice"
    return True


class ParseDuration(unittest.TestCase):
    def test_v3_formats(self):
        self.assertEqual([parse_duration(x) for x in ("50", "50s", "50 sec", "1:30", "1:02:03", "12.9")],
                         [50, 50, 50, 90, 3723, 12])
        self.assertIsNone(parse_duration("abc"))
        self.assertIsNone(parse_duration(""))


class OneBlock(unittest.TestCase):
    def test_every_shot_kept_at_full_length_and_cuts_stay(self):
        m = mat("A", [4, 6, 10])
        p = plan_block_split([m])
        self.assertEqual([(s.in_frame, s.out_frame) for s in p.segments], [(0, 100), (100, 250), (250, 500)])
        self.assertEqual(p.frames, m.total_frames)                      # nothing trimmed, nothing dropped
        self.assertTrue(p.shot_cuts)                                    # the cuts are kept, not merged into one piece

    def test_a_sub_second_scene_is_absorbed_not_cut_out(self):
        m = Material("A", FPS, 200, [(0, 50), (50, 60), (60, 200)])       # the middle scene is 0.4 s
        p = plan_block_split([m])
        self.assertEqual([(s.in_frame, s.out_frame) for s in p.segments], [(0, 60), (60, 200)])
        self.assertEqual(p.frames, 200)

    def test_clips_stay_in_the_order_given_and_a_clip_without_cuts_is_whole(self):
        p = plan_block_split([mat("A", [8]), mat("B", [3, 3])])
        self.assertEqual([s.source for s in p.segments], ["A", "B", "B"])

    def test_edl_with_touching_cuts_validates_and_survives_save_and_load(self):
        with tempfile.TemporaryDirectory() as t:
            m = mat("A", [4, 6])
            edl = EDL("x", FPS, {"A": {"key": "k", "path": "/x/a.mp4"}}, list(plan_block_split([m]).segments), True)
            edl.validate({"A": m.total_frames})
            edl.save(Path(t) / "e.json")
            again = EDL.load(Path(t) / "e.json")
            self.assertTrue(again.shot_cuts)
            self.assertEqual(len(again.segments), 2)
        plain = EDL("x", FPS, {"A": {"key": "k", "path": "/x/a.mp4"}}, list(plan_block_split([m]).segments))
        with self.assertRaises(PlanError):
            plain.validate()                                            # without the flag touching pieces are still refused


class StoryOrder(unittest.TestCase):
    def test_order_is_chronological_and_total_close_to_the_ask(self):
        mats = [mat("A", [10, 20, 10]), mat("B", [15, 15])]
        p = plan_story_order(mats, 40, CutConfig())
        self.assertEqual(p.mode, "ORDER")
        order = [(s.source, s.in_frame) for s in p.segments]
        self.assertEqual(order, sorted(order, key=lambda x: (x[0], x[1])))      # A before B, each clip's shots in order
        self.assertAlmostEqual(secs(p), 40, delta=3)
        self.assertTrue(covered(p))

    def test_each_shot_is_trimmed_in_proportion_and_starts_0_15_s_in(self):
        p = plan_story_order([mat("A", [10, 30])], 20, CutConfig())
        a, b = p.segments
        self.assertEqual((a.in_frame, a.length), (4, 125))              # 10 s shot -> 5 s piece (int(10*0.5)), start 0.15 s -> frame 4
        self.assertEqual(a.length / 25, 5)
        self.assertEqual(b.in_frame, 250 + 4)
        self.assertEqual(b.length / 25, 15)                             # last shot: int(leftover)

    def test_never_shuffles_even_with_many_shots(self):
        mats = [mat("A", [5] * 12)]
        p = plan_story_order(mats, 30, CutConfig())
        starts = [s.in_frame for s in p.segments]
        self.assertEqual(starts, sorted(starts))

    def test_shots_shorter_than_the_minimum_are_left_out(self):
        p = plan_story_order([Material("A", FPS, 300, [(0, 50), (50, 100), (100, 300)])], 10, CutConfig())    # 2 s, 2 s, 8 s
        self.assertEqual(len(p.segments), 1)
        self.assertGreaterEqual(p.segments[0].in_frame, 100)

    def test_a_shot_wholly_inside_a_keep_range_is_placed_whole(self):
        m = mat("A", [10, 6, 10])
        p = plan_story_order([m], 20, CutConfig(), keeps={"A": [(250, 400)]})       # the 6 s middle shot, frames 250-400
        self.assertIn(150, [s.length for s in p.segments])                          # 6 s = 150 frames, whole
        self.assertTrue(covered(p))

    def test_nothing_usable_falls_back_to_block(self):
        p = plan_story_order([Material("A", FPS, 50, [(0, 25), (25, 50)])], 10, CutConfig())     # a 2 s clip, shot_min is 3
        self.assertEqual((p.mode, p.segments), ("BLOCK", []))


class AutoShots(unittest.TestCase):
    def test_plenty_makes_3_to_4_second_pieces_and_never_repeats_a_spot(self):
        mats = [mat("A", [20, 20, 20]), mat("B", [30, 30])]
        p = plan_auto_shots(mats, 30, CutConfig(), probe=fake_probe(), seed=1)
        self.assertEqual(p.mode, "SHOTS")
        self.assertEqual(secs(p), 30)
        self.assertTrue(all(3 <= s.length / 25 <= 4 for s in p.segments[:-1]))  # 3-4 s pieces
        self.assertTrue(3 <= p.segments[-1].length / 25 < 7)                    # the last takes the remainder
        self.assertTrue(covered(p))

    def test_same_seed_same_cut_different_seed_different_cut(self):
        mats = [mat("A", [20, 20, 20]), mat("B", [30, 30])]
        a = plan_auto_shots(mats, 30, probe=fake_probe(), seed=5).segments
        b = plan_auto_shots(mats, 30, probe=fake_probe(), seed=5).segments
        c = plan_auto_shots(mats, 30, probe=fake_probe(), seed=6).segments
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_pieces_come_from_across_the_shots_not_one_after_another(self):
        mats = [mat("A", [20, 20, 20])]
        p = plan_auto_shots(mats, 24, probe=fake_probe(), seed=2)
        shots_used = {s.in_frame // 500 for s in p.segments}
        self.assertGreaterEqual(len(shots_used), 3)                             # interleaved over all three shots

    def test_scarce_material_gives_longer_pieces_one_per_shot(self):
        mats = [mat("A", [8, 8, 8])]                                            # ~22 s usable for 30 s asked = short, but...
        p = plan_auto_shots(mats, 14, probe=fake_probe(), seed=3)               # 22.2 s usable vs 14 s asked: scarce
        self.assertEqual(p.mode, "LONG")
        self.assertEqual(len(p.segments), 3)
        self.assertAlmostEqual(secs(p), 14, delta=1)
        self.assertTrue(covered(p))

    def test_short_material_uses_it_all(self):
        mats = [mat("A", [5, 5])]
        p = plan_auto_shots(mats, 60, probe=fake_probe(), seed=3)
        self.assertEqual(p.mode, "FULL")
        self.assertEqual(secs(p), 8)                                             # 2 x int(5 - 0.2): V3 pieces are whole seconds

    def test_every_piece_skips_the_first_0_2_s_of_its_shot(self):
        mats = [mat("A", [30])]
        p = plan_auto_shots(mats, 9, probe=fake_probe(), seed=1)
        self.assertTrue(all(s.in_frame >= 5 for s in p.segments))

    def test_duplicates_are_dropped_and_counted(self):
        table = {("A", 0): (0xFF00FF00FF00FF00, 120, 20), ("A", 20): (0xFF00FF00FF00FF01, 120, 20)}   # 1 bit apart
        p = plan_auto_shots([mat("A", [20, 20, 20])], 12, probe=fake_probe(table), seed=1)
        self.assertEqual(p.stats["dup"], 1)
        self.assertEqual(p.stats["shots"], len(p.segments))

    def test_bad_shots_stay_in_by_default_and_go_with_skip_when_there_is_enough(self):
        table = {("A", 0): (0x00000000FFFFFFFF, 5.0, 20)}                        # shot 1 far too dark
        mats = [mat("A", [20, 20, 20, 20])]
        used = plan_auto_shots(mats, 10, probe=fake_probe(table), seed=1)
        self.assertTrue(used.stats["used_bad"])
        skipped = plan_auto_shots(mats, 10, quality_action="skip", probe=fake_probe(table), seed=1)
        self.assertFalse(skipped.stats["used_bad"])
        self.assertTrue(all(s.in_frame >= 500 for s in skipped.segments))        # nothing from the dark first shot
        short = plan_auto_shots([mat("A", [20, 6])], 24, quality_action="skip", probe=fake_probe({("A", 0): (0x00000000FFFFFFFF, 5.0, 20)}), seed=1)
        self.assertTrue(short.stats["used_bad"])                                 # not enough good material: it comes back

    def test_blown_out_and_blurred_are_flagged_too(self):
        table = {("A", 0): (0x00000000FFFFFFFF, 250.0, 20), ("A", 20): (0xFFFFFFFF00000000, 120.0, 1.0)}
        p = plan_auto_shots([mat("A", [20, 20, 20])], 9, probe=fake_probe(table), quality_action="skip", seed=1)
        self.assertEqual(p.stats["bad"], 2)

    def test_keep_range_goes_first_whole_and_is_never_repeated(self):
        mats = [mat("A", [20, 20, 20])]
        p = plan_auto_shots(mats, 24, probe=fake_probe(), keeps={"A": [(500, 650)]}, seed=1)     # keep 20-26 s
        self.assertEqual((p.segments[0].in_frame, p.segments[0].out_frame), (500, 650))
        self.assertEqual(secs(p), 24)
        self.assertTrue(covered(p))                                              # nothing else overlaps the kept 6 s

    def test_a_keep_range_as_long_as_the_ask_leaves_nothing_for_auto(self):
        p = plan_auto_shots([mat("A", [20])], 10, probe=fake_probe(), keeps={"A": [(0, 250)]}, seed=1)
        self.assertEqual([(s.in_frame, s.out_frame) for s in p.segments], [(0, 250)])

    def test_probe_cap_and_no_probe_needed_when_filters_are_off(self):
        calls = []
        cfg = CutConfig(dup_filter=False, quality_filter=False)
        plan_auto_shots([mat("A", [20, 20, 20])], 12, cfg, probe=lambda *a: calls.append(a) or (None, None, None), seed=1)
        self.assertEqual(calls, [])

    def test_a_clip_with_no_scene_cuts_is_one_shot(self):
        p = plan_auto_shots([mat("A", [60])], 12, probe=fake_probe(), seed=1)
        self.assertEqual(secs(p), 12)

    def test_different_frame_rates_are_refused(self):
        with self.assertRaises(PlanError):
            plan_block_split([mat("A", [5]), Material("B", Fraction(30000, 1001), 300, [(0, 300)])])

    def test_ntsc_frames_come_out_whole(self):
        fps = Fraction(30000, 1001)
        m = Material("A", fps, 3000, [(0, 1000), (1000, 2000), (2000, 3000)])
        p = plan_story_order([m], 60, CutConfig())
        self.assertTrue(all(isinstance(s.in_frame, int) and isinstance(s.out_frame, int) for s in p.segments))
        self.assertTrue(all(s.out_frame <= 3000 for s in p.segments))


class CliErrors(unittest.TestCase):
    def test_a_refused_command_prints_a_message_and_exits_1_not_a_traceback(self):
        # regression: a local `import JobError` made every caught CLI error crash with UnboundLocalError
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = main(["plan", "nofile.mp4"])
        self.assertEqual(rc, 1)
        self.assertIn("error: give exactly one of --keep or --cut", err.getvalue())


class SanitisedConfig(unittest.TestCase):
    def test_v3_clamps(self):
        c = CutConfig(shot_min=0, shot_max=-4, buffer_seconds=9999).sanitised()
        self.assertEqual((c.shot_min, c.shot_max, c.buffer_seconds), (1, 1, 300))
        c = CutConfig(shot_min=50, shot_max=500).sanitised()
        self.assertEqual((c.shot_min, c.shot_max), (30, 60))


# --- real footage: conform, analyze, plan, CLI ---------------------------------------------

def make_shots(path: Path, sources=("testsrc2", "smptebars", "rgbtestsrc", "yuvtestsrc"), seconds=8):
    """A clip of hard scene changes: a different test picture in every shot."""
    parts, labels = [], []
    for i, name in enumerate(sources):
        parts += ["-f", "lavfi", "-i", f"{name}=s=320x180:r=25:d={seconds}"]
        labels.append(f"[{i}:v]")
    a = ["-f", "lavfi", "-i", f"aevalsrc=exprs='0.1*sin(2*PI*440*t)|0.1*sin(2*PI*440*t)':sample_rate=48000:duration={seconds * len(sources)}"]
    graph = "".join(labels) + f"concat=n={len(sources)}:v=1:a=0[v]"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *parts, *a, "-filter_complex", graph, "-map", "[v]",
                    "-map", f"{len(sources)}:a", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "25", "-c:a", "aac", str(path)],
                   check=True)


class RealFootage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._t = tempfile.TemporaryDirectory()
        cls.root = Path(cls._t.name)
        make_shots(cls.root / "story.mp4")                                    # 32 s, cuts at 8, 16, 24
        make_shots(cls.root / "other.mp4", ("testsrc", "rgbtestsrc"), 10)           # 20 s, one cut at 10

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def test_scene_analysis_feeds_the_planners(self):
        res = conform(self.root / "story.mp4", self.root / "cache")
        an = analyze(res)
        self.assertEqual(len(an["scenes"]), 4)
        m = material_from("story", res, an, FPS)
        block = plan_block_split([m])
        self.assertEqual([s.length // 25 for s in block.segments], [8, 8, 8, 8])
        self.assertEqual(block.frames, m.total_frames)

    def test_auto_shots_with_the_real_probe_runs_and_caches(self):
        res = conform(self.root / "story.mp4", self.root / "cache")
        m = material_from("story", res, analyze(res), FPS)
        p = plan_auto_shots([m], 12, seed=4)                                  # the real ffmpeg probe, no injection
        self.assertEqual(p.stats["dup"], 0)                                   # four different colours
        self.assertAlmostEqual(secs(p), 12, delta=1)
        self.assertTrue((res.directory / "shotprobes.json").is_file())        # measurements cached for next time
        again = plan_auto_shots([m], 12, seed=4)
        self.assertEqual(p.segments, again.segments)

    def test_identical_shots_are_found_as_duplicates(self):
        make_shots(self.root / "same.mp4", ("testsrc2", "testsrc2"), 8)
        res = conform(self.root / "same.mp4", self.root / "cache")
        an = analyze(res)
        m = material_from("same", res, an, FPS)
        # force two scenes of the same picture
        m.scenes = [(0, 200), (200, m.total_frames)]
        p = plan_auto_shots([m], 6, seed=1)
        self.assertEqual(p.stats["dup"], 1)

    def test_cli_makes_an_edl_for_each_mode_and_it_renders(self):
        cache = str(self.root / "cache")
        for mode, extra in (("block", []), ("story_order", ["--dur", "20"]), ("auto", ["--dur", "15", "--seed", "1"])):
            out = self.root / f"{mode}.json"
            rc = main(["autocut", str(self.root / "story.mp4"), str(self.root / "other.mp4"), "--mode", mode,
                       "--out", str(out), "--cache", cache, *extra])
            self.assertEqual(rc, 0)
            edl = EDL.load(out)
            edl.validate()
            self.assertEqual(set(edl.sources), {"story", "other"})
        block = EDL.load(self.root / "block.json")
        self.assertTrue(block.shot_cuts)
        self.assertEqual(block.total_frames, 52 * 25)                          # 32 s + 20 s, every shot whole
        self.assertAlmostEqual(EDL.load(self.root / "auto.json").total_frames / 25, 15, delta=1)

    def test_cli_buffer_keep_and_refusals(self):
        cache = str(self.root / "cache")
        out = self.root / "k.json"
        rc = main(["autocut", str(self.root / "story.mp4"), "--mode", "auto", "--dur", "20", "--buffer", "--seed", "1",
                   "--keep", "story=00:00:00:00-00:00:06:00", "--out", str(out), "--cache", cache])
        self.assertEqual(rc, 0)
        edl = EDL.load(out)
        self.assertEqual((edl.segments[0].in_frame, edl.segments[0].out_frame), (0, 150))      # the kept 6 s first, whole
        # 20 s + 10 s buffer = 30 s asked, 6 s kept, but only 3 x 7.8 s of other material: V3's SHORT case uses whole
        # seconds of all of it (3 x 7) and stops at 27 s rather than repeating anything
        self.assertEqual(edl.total_frames / 25, 27)
        self.assertNotEqual(main(["autocut", str(self.root / "story.mp4"), "--mode", "auto", "--out", str(out), "--cache", cache]), 0)
        self.assertNotEqual(main(["autocut", str(self.root / "story.mp4"), "--dur", "10", "--keep", "nope=1s-2s",
                                  "--out", str(out), "--cache", cache]), 0)

    def test_the_plan_edl_renders_to_the_right_length(self):
        from newsedit_core.render import render
        res = conform(self.root / "story.mp4", self.root / "cache")
        m = material_from("story", res, analyze(res), FPS)
        edl, plan = plan_edl("t", [m], {"story": res}, "story_order", 16)
        out = self.root / "so.mp4"
        render(edl, self.root / "cache", out)
        info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(out)],
                                         capture_output=True, text=True).stdout)
        self.assertAlmostEqual(float(info["format"]["duration"]), edl.total_frames / 25, delta=0.1)

    def test_plan_edl_refuses_bad_asks(self):
        res = conform(self.root / "story.mp4", self.root / "cache")
        m = material_from("story", res, analyze(res), FPS)
        with self.assertRaises(PlanError):
            plan_edl("t", [m], {"story": res}, "auto", None)
        with self.assertRaises(PlanError):
            plan_edl("t", [m], {"story": res}, "weird", 10)


if __name__ == "__main__":
    unittest.main()
