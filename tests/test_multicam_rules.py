import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from newsedit_core import (Decision, MultiCam, MultiCamError, ShotRules, audio_follow, conform, envelopes_from_cache,
                           pattern, run_audio_follow, run_pattern)
from newsedit_core.multicam import Source
from tests.golden import make_mic_cam

SR = 48000
QUIET, LOUD = -70.0, -20.0


def fake(confirmed=True) -> MultiCam:
    """Cameras A (reference, 1000 frames), B (starts at timeline 25, 800 frames), C (1000 frames); sound from R. No files."""
    mc = MultiCam("t", Fraction(25), "A", "R", SR)
    mc.sources["A"] = Source("A", "ka", "/a", "video", 0, True, 1000, 40 * SR)
    mc.sources["B"] = Source("B", "kb", "/b", "video", -25 * SR // 25, confirmed, 800, 32 * SR)
    mc.sources["C"] = Source("C", "kc", "/c", "video", 0, confirmed, 1000, 40 * SR)
    mc.sources["R"] = Source("R", "kr", "/r", "audio", 0, True, None, 40 * SR)
    return mc


def levels(n, lo, speaking, base=QUIET, bleed=-45.0):
    """dB per frame for each camera. `speaking` = {camera: [(from, to), ...]} in timeline frames. Others hear it at `bleed`."""
    out = {c: [base] * n for c in "ABC"}
    for cam, spans in speaking.items():
        for a, b in spans:
            for t in range(a, b):
                for c in "ABC":
                    out[c][t - lo] = LOUD if c == cam else max(out[c][t - lo], bleed)
    return out


def camera_at(decisions, t):
    for d in decisions:
        if d.in_frame <= t < d.out_frame:
            return d.camera
    return None


def tiles(testcase, decisions, lo, hi):
    testcase.assertEqual(decisions[0].in_frame, lo)
    testcase.assertEqual(decisions[-1].out_frame, hi)
    for a, b in zip(decisions, decisions[1:]):
        testcase.assertEqual(a.out_frame, b.in_frame)


class AudioFollowTests(unittest.TestCase):
    rules = ShotRules(min_seconds=2, max_seconds=12, wide="C")

    def test_follows_the_louder_microphone(self):
        mc, lo, hi = fake(), 30, 430
        res = audio_follow(mc, levels(hi - lo, lo, {"A": [(30, 230)], "B": [(230, 430)]}), lo, hi, ShotRules())
        self.assertEqual([d.camera for d in res.decisions], ["A", "B"])
        self.assertLessEqual(abs(res.decisions[0].out_frame - 230), 6)
        tiles(self, res.decisions, lo, hi)
        self.assertTrue(all(d.origin == "auto" for d in res.decisions))

    def test_a_short_interjection_does_not_cut(self):
        mc, lo, hi = fake(), 30, 330
        lv = levels(hi - lo, lo, {"A": [(30, 330)]})
        for t in range(150, 155):                                        # B shouts for 0.2 s, shorter than the hold time
            lv["B"][t - lo], lv["A"][t - lo] = LOUD, QUIET
        res = audio_follow(mc, lv, lo, hi, ShotRules())
        self.assertEqual([d.camera for d in res.decisions], ["A"])

    def test_a_small_difference_does_not_cut(self):
        mc, lo, hi = fake(), 30, 330
        lv = levels(hi - lo, lo, {"A": [(30, 330)]})
        lv["B"] = [LOUD - 3.0] * (hi - lo)                               # B only 3 dB under A: inside the 6 dB margin
        lv["A"] = [LOUD] * (hi - lo)
        res = audio_follow(mc, lv, lo, hi, ShotRules())
        self.assertEqual(len({d.camera for d in res.decisions}), 1)

    def test_fast_back_and_forth_still_respects_the_minimum_shot(self):
        mc, lo, hi = fake(), 30, 630
        spans = {"A": [(t, t + 20) for t in range(30, 630, 40)], "B": [(t, t + 20) for t in range(50, 630, 40)]}
        res = audio_follow(mc, levels(hi - lo, lo, spans), lo, hi, ShotRules(min_seconds=2, max_seconds=12))
        tiles(self, res.decisions, lo, hi)
        self.assertTrue(all(d.length >= 50 for d in res.decisions), [d.length for d in res.decisions])

    def test_a_very_long_shot_is_cut_away_to_the_most_active_other_camera(self):
        mc, lo, hi = fake(), 30, 750                                     # 28.8 s of A talking
        lv = levels(hi - lo, lo, {"A": [(30, 750)]})
        lv["C"] = [-30.0] * (hi - lo)                                    # C's mic hears more of A than B's does
        res = audio_follow(mc, lv, lo, hi, ShotRules(min_seconds=2, max_seconds=12))
        tiles(self, res.decisions, lo, hi)
        self.assertTrue(all(d.length <= 300 for d in res.decisions), [d.length for d in res.decisions])
        self.assertEqual({d.camera for d in res.decisions if d.camera != "A"}, {"C"})
        self.assertGreaterEqual(len(res.decisions), 3)

    def test_silence_shows_the_wide_camera_and_speech_brings_the_speaker_back(self):
        mc, lo, hi = fake(), 30, 530
        lv = levels(hi - lo, lo, {"A": [(30, 130)], "B": [(380, 530)]}, base=-90.0, bleed=-90.0)
        res = audio_follow(mc, lv, lo, hi, self.rules)
        self.assertEqual(camera_at(res.decisions, 60), "A")
        self.assertEqual(camera_at(res.decisions, 250), "C")             # nobody speaks: wide
        self.assertEqual(camera_at(res.decisions, 450), "B")
        stay = audio_follow(mc, lv, lo, hi, ShotRules(min_seconds=2, max_seconds=100))
        self.assertEqual(camera_at(stay.decisions, 250), "A")            # no wide camera set: stay on the last speaker

    def test_only_cameras_with_picture_and_confirmed_are_used(self):
        mc, lo, hi = fake(), 0, 300                                      # B has no picture before frame 25
        lv = levels(hi - lo, lo, {"B": [(0, 300)]})
        res = audio_follow(mc, lv, lo, hi, ShotRules())
        self.assertNotEqual(camera_at(res.decisions, 10), "B")
        self.assertEqual(camera_at(res.decisions, 200), "B")
        mc2 = fake(confirmed=False)
        res = audio_follow(mc2, levels(300, 0, {"B": [(0, 300)]}), 0, 300, ShotRules())
        self.assertEqual({d.camera for d in res.decisions}, {"A"})      # B and C are not confirmed

    def test_bad_inputs_are_explained(self):
        mc = fake()
        with self.assertRaises(MultiCamError):
            audio_follow(mc, levels(100, 0, {}), 0, 100, ShotRules(min_seconds=5, max_seconds=6))   # max < 2 * min
        with self.assertRaises(MultiCamError):
            audio_follow(mc, levels(100, 0, {}), 0, 90, ShotRules())                                  # wrong length
        with self.assertRaises(MultiCamError):
            audio_follow(mc, levels(100, 0, {}), 0, 100, ShotRules(wide="Z"))
        with self.assertRaises(MultiCamError):
            audio_follow(mc, levels(100, 0, {}), 10, 10, ShotRules())


class PatternTests(unittest.TestCase):
    def test_repeats_the_rhythm(self):
        mc = fake()
        res = pattern(mc, [("A", 4), ("C", 3)], 30, 30 + 7 * 25 * 2)
        self.assertEqual([(d.camera, d.length) for d in res.decisions], [("A", 100), ("C", 75), ("A", 100), ("C", 75)])
        self.assertTrue(all(d.origin == "pattern" for d in res.decisions))

    def test_a_camera_without_picture_gives_its_turn_to_the_next(self):
        mc = fake()
        res = pattern(mc, [("B", 3), ("A", 4)], 0, 175)                  # B starts at 25: A takes the first turn
        self.assertEqual(res.decisions[0].camera, "A")
        self.assertTrue(any("took its turn" in n for n in res.notes))
        tiles(self, res.decisions, 0, 175)

    def test_a_short_stub_at_the_end_joins_the_last_shot(self):
        mc = fake()
        res = pattern(mc, [("A", 4), ("C", 3)], 30, 30 + 100 + 75 + 20)
        tiles(self, res.decisions, 30, 225)
        self.assertTrue(all(d.length >= 50 for d in res.decisions))

    def test_steps_must_respect_the_limits_and_the_cameras(self):
        mc = fake()
        for steps in ([("A", 1)], [("A", 30)], [("Z", 3)], [], [("R", 3)], ["A"]):
            with self.assertRaises(MultiCamError, msg=str(steps)):
                pattern(mc, steps, 0, 200)

    def test_without_loop_it_stops_after_one_pass(self):
        mc = fake()
        res = pattern(mc, [("A", 4), ("C", 3)], 30, 900, loop=False)
        self.assertEqual(res.decisions[-1].out_frame, 30 + 175)


class OverrideTests(unittest.TestCase):
    def project(self):
        mc = fake()
        mc.decisions = [Decision(0, 300, "A", "auto"), Decision(300, 600, "B", "auto")]
        return mc

    def test_manual_choice_wins_and_the_rest_is_trimmed_around_it(self):
        mc = self.project()
        mc.override(100, 150, "C")
        eff = mc.effective()
        self.assertEqual([(d.in_frame, d.out_frame, d.camera, d.origin) for d in eff],
                         [(0, 100, "A", "auto"), (100, 150, "C", "manual"), (150, 300, "A", "auto"), (300, 600, "B", "auto")])
        self.assertEqual(mc.compile().total_frames, 600)

    def test_overrides_survive_running_the_rule_again(self):
        mc = self.project()
        mc.override(100, 150, "C")
        mc.decisions = [Decision(0, 600, "A", "auto")]                   # as if audio-follow were run again
        eff = mc.effective()
        self.assertEqual([d.camera for d in eff], ["A", "C", "A"])
        self.assertEqual(sum(d.length for d in eff), 600)

    def test_clearing_gives_the_range_back_to_the_rules(self):
        mc = self.project()
        mc.override(100, 150, "C")
        mc.clear_override(100, 150)
        self.assertEqual([(d.in_frame, d.out_frame, d.camera) for d in mc.effective()], [(0, 300, "A"), (300, 600, "B")])
        self.assertEqual(mc.overrides, [])
        self.assertEqual(sum(d.length for d in mc.effective()), 600)

    def test_a_new_override_trims_an_older_one(self):
        mc = self.project()
        mc.override(100, 200, "C")
        mc.override(150, 250, "B")
        self.assertEqual([(d.in_frame, d.out_frame, d.camera) for d in mc.overrides],
                         [(100, 150, "C"), (150, 250, "B")])

    def test_a_leftover_sliver_joins_a_neighbour_but_the_manual_choice_is_never_changed(self):
        mc = self.project()
        mc.override(10, 290, "C")                                        # leaves A 0-10 and A 290-300, both far under 2 s
        eff = mc.effective()
        by = {(d.in_frame, d.out_frame): d for d in eff}
        self.assertEqual((by[(0, 10)].camera, by[(0, 10)].origin), ("C", "auto"))    # only neighbour is the manual shot
        self.assertEqual((by[(290, 300)].camera, by[(290, 300)].origin), ("B", "auto"))  # prefers the rules' own neighbour
        self.assertEqual((by[(10, 290)].camera, by[(10, 290)].origin), ("C", "manual"))
        self.assertEqual(sum(d.length for d in eff), 600)

    def test_bad_overrides_are_refused(self):
        mc = self.project()
        for args in ((50, 50, "A"), (60, 50, "A"), (0, 100, "B"), (0, 100, "Z"), (0, 100, "R"), (900, 1100, "A")):
            with self.assertRaises(MultiCamError, msg=str(args)):
                mc.override(*args)

    def test_saved_and_loaded_with_overrides_and_old_files_still_load(self):
        mc = self.project()
        mc.override(100, 150, "C")
        mc.min_shot_seconds = 3.0
        d = mc.to_dict()
        back = MultiCam.from_dict(d)
        self.assertEqual(back.to_dict(), d)
        self.assertEqual(back.effective(), mc.effective())
        for k in ("overrides", "min_shot_seconds"):
            d.pop(k)                                                     # a stage 9b file has neither
        old = MultiCam.from_dict(d)
        self.assertEqual((old.overrides, old.min_shot_seconds), ([], 2.0))


class RealAudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root, cls.cache = Path(cls._tmp.name), Path(cls._tmp.name) / "cache"
        # A speaks at timeline 1-3 s. B's clock is 1.0 s behind A's (clip time = timeline - 1), B speaks at timeline 5-8 s = clip 4-7 s
        make_mic_cam(cls.root / "A.mp4", [(1, 3)], 10)
        make_mic_cam(cls.root / "B.mp4", [(4, 7)], 8)
        cls.res = {k: conform(cls.root / f"{k}.mp4", cls.cache) for k in "AB"}

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def project(self):
        mc = MultiCam("t", Fraction(25))
        mc.add_source("A", self.res["A"], reference=True)
        mc.add_source("B", self.res["B"])
        mc.set_offset("B", -SR, confirm=True)
        return mc

    def test_loudness_is_placed_through_each_cameras_offset(self):
        env = envelopes_from_cache(self.project(), self.cache, 0, 250)
        loud = lambda cam, t: env[cam][t] > -25
        self.assertTrue(loud("A", 50) and not loud("B", 50))             # timeline 2 s: A's own mic
        self.assertTrue(loud("B", 150) and not loud("A", 150))           # timeline 6 s: B's mic, shifted by the offset
        self.assertFalse(loud("B", 100))                                 # timeline 4 s: nobody
        self.assertFalse(loud("A", 200))

    def test_audio_follow_from_real_clips_and_pattern_run_store_their_result(self):
        mc = self.project()
        res = run_audio_follow(mc, self.cache, ShotRules(min_seconds=1, max_seconds=12))
        self.assertEqual(mc.decisions, res.decisions)
        self.assertEqual(camera_at(mc.effective(), 50), "A")
        self.assertEqual(camera_at(mc.effective(), 160), "B")
        self.assertEqual(mc.min_shot_seconds, 1.0)
        run_pattern(mc, [("A", 3), ("B", 3)])
        self.assertTrue(all(d.origin == "pattern" for d in mc.decisions))


if __name__ == "__main__":
    unittest.main()


class WideMicLoudTests(unittest.TestCase):
    def test_a_loud_wide_microphone_does_not_hold_the_cut_on_the_wide_shot(self):
        mc, lo, hi = fake(), 30, 930
        n = hi - lo
        out = {c: [-70.0] * n for c in "ABC"}
        for t in range(lo, hi):
            who = "A" if t < 330 else ("B" if t < 630 else "A")
            out["C"][t - lo] = -15.0                      # the wide camera's mic is the loudest all the time
            for c in "AB":
                out[c][t - lo] = -25.0 if c == who else -40.0
        res = audio_follow(mc, out, lo, hi, ShotRules(wide="C"))
        self.assertEqual(camera_at(res.decisions, 100), "A")
        self.assertEqual(camera_at(res.decisions, 500), "B")
        self.assertEqual(camera_at(res.decisions, 800), "A")
        wide_frames = sum(d.out_frame - d.in_frame for d in res.decisions if d.camera == "C")
        self.assertLessEqual(wide_frames, 160)            # only the cutaway the 12 s limit forces, not the whole interview
