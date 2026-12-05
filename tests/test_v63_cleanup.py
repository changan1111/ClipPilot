"""V6.3: interview clean-up (pauses and filler words)."""
import os
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

from newsedit_core import cleanup as C
from newsedit_core import words as W
from newsedit_core.multicam import Decision

FPS = 25.0


def D(a, b, cam="A"):
    return Decision(a, b, cam, "auto")


class FakeMC:
    def __init__(self, ok=True):
        self._ok = ok

    def ok(self, camera, a, b):
        return self._ok


class Pauses(unittest.TestCase):
    def test_only_pauses_longer_than_the_trigger_are_shortened_to_the_kept_length(self):
        r = C.pause_removals([(0, 25), (100, 175), (300, 330)], FPS, "standard")           # 1.0 s, 3.0 s, 1.2 s
        self.assertEqual([(x.start, x.end) for x in r], [(106, 169), (306, 324)])           # leaves 12 frames (0.5 s) of each
        self.assertTrue(all(x.kind == "pause" and x.id == f"pause-{x.start}" for x in r))

    def test_levels(self):
        pause = [(0, 100)]                                                                   # 4 s
        for level, kept in (("gentle", 0.8), ("standard", 0.5), ("tight", 0.35)):
            r = C.pause_removals(pause, FPS, level)
            self.assertAlmostEqual(100 - r[0].length, round(kept * FPS), delta=1)
        self.assertEqual(C.pause_removals(pause, FPS, "off"), [])
        with self.assertRaises(C.CleanupError):
            C.check_level("aggressive")


class Fillers(unittest.TestCase):
    F = C.filler_set()

    def test_a_filler_with_a_gap_is_removed_clear_of_the_neighbouring_words(self):
        words = [(0.0, 0.8, "So", 0.9), (1.4, 1.7, "um", 0.9), (2.2, 3.0, "this", 0.9)]
        r, st = C.filler_removals(words, self.F, FPS)
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0].text, "um")
        self.assertGreaterEqual(r[0].start / FPS, 0.8 + C.EDGE_MARGIN_S - 0.05)             # not inside "So"
        self.assertLessEqual(r[0].end / FPS, 2.2 - C.EDGE_MARGIN_S + 0.05)                  # not inside "this"
        self.assertEqual(st["removed"], 1)

    def test_a_filler_with_no_clean_gap_is_left_in(self):
        words = [(0.0, 0.8, "So", 0.9), (0.85, 1.15, "uh,", 0.9), (1.18, 2.0, "this", 0.9)]
        r, st = C.filler_removals(words, self.F, FPS)
        self.assertEqual(r, [])
        self.assertEqual((st["heard"], st["no_clean_gap"]), (1, 1))

    def test_one_gap_is_enough_and_only_that_side_is_cut(self):
        words = [(0.0, 0.8, "So", 0.9), (0.84, 1.2, "Um.", 0.9), (1.9, 2.5, "this", 0.9)]    # gap after only
        r, _ = C.filler_removals(words, self.F, FPS)
        self.assertEqual(len(r), 1)
        self.assertGreaterEqual(r[0].start / FPS, 0.84 - 0.05)

    def test_unsure_or_oddly_long_fillers_are_left_in_and_ordinary_words_are_never_touched(self):
        words = [(0.0, 0.5, "well", 0.9), (1.0, 1.3, "um", 0.2), (2.0, 4.0, "uh", 0.9), (5.0, 5.3, "umbrella", 0.9)]
        r, st = C.filler_removals(words, self.F, FPS)
        self.assertEqual(r, [])
        self.assertEqual(st["doubtful"], 2)

    def test_the_filler_list_can_be_changed_for_another_language(self):
        with mock.patch.dict(os.environ, {"NEWSEDIT_FILLERS": "matlab, toh"}):
            self.assertEqual(C.filler_set(), frozenset({"matlab", "toh"}))
        self.assertIn("um", C.filler_set())


class Frames(unittest.TestCase):
    def test_removing_frames_keeps_everything_else_in_order_and_marks_the_joins(self):
        pieces = C.subtract([D(0, 100, "A"), D(100, 200, "B")], [(40, 60), (90, 120)])
        self.assertEqual([(d.camera, d.in_frame, d.out_frame, j) for d, j in pieces],
                         [("A", 0, 40, False), ("A", 60, 90, True), ("B", 120, 200, True)])

    def test_the_jump_on_the_same_camera_is_hidden_by_the_wide(self):
        pieces = C.subtract([D(0, 100, "A")], [(40, 60)])
        out, jumps = C.cover_jump_cuts(pieces, FakeMC(), "W", 25)
        self.assertEqual([(d.camera, d.in_frame, d.out_frame) for d in out], [("A", 0, 40), ("W", 60, 100)])
        self.assertEqual((jumps[0]["hidden"], jumps[0]["by"]), (True, "W"))

    def test_a_join_between_different_cameras_is_not_a_jump(self):
        out, jumps = C.cover_jump_cuts(C.subtract([D(0, 50, "A"), D(50, 100, "B")], [(40, 60)]), FakeMC(), "W", 25)
        self.assertEqual([d.camera for d in out], ["A", "B"])
        self.assertEqual(jumps, [])

    def test_a_jump_that_cannot_be_hidden_is_reported_and_left(self):
        out, jumps = C.cover_jump_cuts(C.subtract([D(0, 100, "A")], [(40, 60)]), FakeMC(ok=False), "W", 25)
        self.assertEqual([d.camera for d in out], ["A", "A"])
        self.assertFalse(jumps[0]["hidden"])
        out2, jumps2 = C.cover_jump_cuts(C.subtract([D(0, 100, "A")], [(40, 90)]), FakeMC(), "W", 25)   # rest of the shot too short
        self.assertFalse(jumps2[0]["hidden"])

    def test_a_pause_inside_the_wide_is_not_called_a_jump_cut_to_review(self):
        out, jumps = C.cover_jump_cuts(C.subtract([D(0, 100, "W")], [(40, 60)]), FakeMC(), "W", 25)
        self.assertTrue(jumps[0]["quiet_wide"] and jumps[0]["hidden"])

    def test_trim_keeps_the_first_frames_only(self):
        out = C.trim_programme([D(0, 40, "A"), D(60, 100, "B"), D(100, 160, "A")], 70)
        self.assertEqual([(d.in_frame, d.out_frame) for d in out], [(0, 40), (60, 90)])
        self.assertEqual(C.programme_starts(out, FPS), [0.0, 1.6])


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg needed")
class InterviewWithCleanup(unittest.TestCase):
    """40 s, three cameras. A speaks 0-8 and 11.5-20 (a 3.5 s pause), B speaks 20-40, C is the wide."""

    @classmethod
    def setUpClass(cls):
        cls._t = tempfile.TemporaryDirectory()
        d = Path(cls._t.name)
        a_sp, a_sp2, b_sp = "between(t,0,8)", "between(t,11.5,20)", "between(t,20,40)"
        exprs = {"A": f"0.004+0.6*({a_sp}+{a_sp2})+0.05*{b_sp}", "B": f"0.004+0.6*{b_sp}+0.05*({a_sp}+{a_sp2})",
                 "C": f"0.01+0.7*({a_sp}+{a_sp2}+{b_sp})"}
        for name, colour in (("A", "blue"), ("B", "red"), ("C", "green")):
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=c={colour}:s=640x360:r=25:d=40",
                            "-f", "lavfi", "-i", "anoisesrc=d=40:c=pink:r=48000:a=0.5", "-filter_complex",
                            f"[1:a]volume='{exprs[name]}':eval=frame[a]", "-map", "0:v", "-map", "[a]", "-t", "40", "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", "-c:a", "aac", str(d / f"cam{name}.mp4")], check=True)
        cls.files = [str(d / f"cam{n}.mp4") for n in "ABC"]
        cls.cache = d / "cache"

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def plan(self, **kw):
        from newsedit_core.interview import plan_interview
        kw.setdefault("words", False)
        return plan_interview("t", self.files, self.cache, wide=2, insync=True, **kw)

    def test_nothing_changes_when_clean_up_is_off(self):
        e1, i1 = self.plan()
        e2, i2 = self.plan(tighten="off", fillers=False)
        self.assertEqual(e1.to_dict()["segments"], e2.to_dict()["segments"])
        self.assertIsNone(i2["cleanup"])

    def test_a_long_pause_is_shortened_and_nothing_is_reordered(self):
        base, _ = self.plan(pattern="1:20, 2:20")
        edl, info = self.plan(pattern="1:20, 2:20", tighten="standard")
        cl = info["cleanup"]
        self.assertEqual(cl["pauses"], 1)
        self.assertTrue(2.6 <= cl["removed_s"] <= 3.2, cl["removed_s"])
        self.assertAlmostEqual((base.total_frames - edl.total_frames) / 25, cl["removed_s"], delta=0.1)
        ins = [(s.source, s.in_frame) for s in edl.segments]
        self.assertEqual(sorted(ins, key=lambda x: x[1]), ins)                       # still in the interview's order
        self.assertEqual(cl["items"][0]["kind"], "pause")
        self.assertTrue(any("clean-up:" in n for n in info["notes"]))

    def test_the_jump_cut_inside_one_close_shot_is_hidden_by_the_wide(self):
        edl, info = self.plan(pattern="1:20, 2:20", tighten="standard")
        self.assertEqual(len(info["cleanup"]["jump_cuts"]), 1)
        self.assertTrue(info["cleanup"]["jump_cuts"][0]["hidden"])
        self.assertEqual([s.source for s in edl.segments][:3], ["camA", "camC", "camB"])

    def test_the_length_asked_is_kept(self):
        edl, info = self.plan(pattern="1:20, 2:20", tighten="standard", seconds=30)
        self.assertEqual(edl.total_frames, 30 * 25)

    def test_a_removal_the_editor_switched_off_stays_in(self):
        base, _ = self.plan(pattern="1:20, 2:20")
        _, info = self.plan(pattern="1:20, 2:20", tighten="standard")
        rid = info["cleanup"]["items"][0]["id"]
        edl, info2 = self.plan(pattern="1:20, 2:20", tighten="standard", cleanup_skip=[rid])
        self.assertEqual(edl.total_frames, base.total_frames)
        self.assertTrue(info2["cleanup"]["items"][0]["skipped"])
        self.assertEqual(info2["cleanup"]["removed_s"], 0)

    def test_audio_follow_shortens_the_pause_on_the_wide_without_flagging_a_jump(self):
        base, _ = self.plan()
        edl, info = self.plan(tighten="standard")
        self.assertLess(edl.total_frames, base.total_frames)
        self.assertFalse([j for j in info["cleanup"]["jump_cuts"] if not j["hidden"]])

    def test_filler_words_with_a_gap_are_taken_out_and_the_list_says_which(self):
        def transcribe(audio):
            return [W.Word(4.0, 4.6, "so", 0.9), W.Word(5.2, 5.5, "um", 0.9), W.Word(6.1, 6.8, "this", 0.9),
                    W.Word(14.0, 14.5, "and", 0.9), W.Word(14.52, 14.8, "uh", 0.9), W.Word(14.83, 15.4, "then", 0.9)]
        base, _ = self.plan(pattern="1:20, 2:20")
        edl, info = self.plan(pattern="1:20, 2:20", fillers=True, transcribe=transcribe)
        cl = info["cleanup"]
        self.assertEqual((cl["fillers"], cl["filler_stats"]["no_clean_gap"]), (1, 1))     # the "um" goes, the glued "uh" stays
        self.assertEqual([i["text"] for i in cl["items"] if i["kind"] == "filler"], ["um"])
        self.assertLess(edl.total_frames, base.total_frames)

    def test_a_failing_speech_model_never_stops_the_plan(self):
        def boom(audio):
            raise W.WordsError("model broke")
        edl, info = self.plan(pattern="1:20, 2:20", tighten="standard", fillers=True, transcribe=boom)
        self.assertEqual(info["cleanup"]["pauses"], 1)
        self.assertTrue(any("filler words were not removed" in n for n in info["notes"]))

    def test_filler_words_without_the_model_say_why_and_still_tighten(self):
        with mock.patch.dict(os.environ, {"NEWSEDIT_WORDS": "off"}):
            edl, info = self.plan(pattern="1:20, 2:20", tighten="standard", fillers=True)
        self.assertEqual(info["cleanup"]["pauses"], 1)
        self.assertTrue(any("switched off" in n for n in info["notes"]))

    def test_the_explained_shots_know_where_they_are_in_the_cleaned_programme(self):
        _, info = self.plan(pattern="1:20, 2:20", tighten="standard")
        starts = [e["programme_from_s"] for e in info["decisions"]]
        self.assertEqual(starts, sorted(starts))
        self.assertEqual(starts[0], 0.0)


if __name__ == "__main__":
    unittest.main()
