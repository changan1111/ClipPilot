"""Editing intelligence, stage 1: level balancing, pause snapping, and the reason/confidence/review log for every cut."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np

from newsedit_core import ShotRules, audio_follow
from newsedit_core.editintel import (LOW_CONFIDENCE, analyse, balance, explain, snap_to_pauses, spans_to_mask, summarise)
from tests.test_multicam_rules import fake

FPS = 25


def lv(n, lo, spans, hot=None):
    """Levels (dB per frame). spans = {cam: [(a, b, own_level_db, bleed_on_other_mics_db)]}; silence everywhere else at -70."""
    out = {c: [-70.0] * n for c in "ABC"}
    for cam, items in spans.items():
        for a, b, own, bleed in items:
            for t in range(a, b):
                for c in "ABC":
                    v = own if c == cam else bleed
                    out[c][t - lo] = max(out[c][t - lo], v)
    out["C"] = [-70.0] * n                                     # camera C has a silent microphone unless a test changes it
    return out


class Balance(unittest.TestCase):
    def test_hot_mic_no_longer_wins_while_the_other_person_speaks(self):
        # A's microphone is very hot (-10 dB). B speaks quietly (-30 dB) and A's hot mic hears B at -28 dB: louder than B's own mic.
        mc, lo, hi = fake(), 30, 630
        spans = {"A": [(30, 330, -10, -60)], "B": [(330, 630, -30, -28)]}
        levels = lv(hi - lo, lo, spans)
        raw = audio_follow(mc, levels, lo, hi, ShotRules(balance=False, snap_seconds=0, max_seconds=60))
        bal = audio_follow(mc, levels, lo, hi, ShotRules(balance=True, snap_seconds=0, max_seconds=60))

        def cam(res, t):
            return next(d.camera for d in res.decisions if d.in_frame <= t < d.out_frame)
        self.assertEqual(cam(raw, 450), "A", "without balancing the hot mic wins (the problem being fixed)")
        self.assertEqual(cam(bal, 450), "B")
        self.assertEqual(cam(bal, 100), "A")

    def test_dead_mic_is_reported_and_never_wins(self):
        lv_ = {"A": np.full(100, -70.0), "B": np.concatenate([np.full(50, -20.0), np.full(50, -60.0)])}
        bal, norm, dead = balance(lv_, -50.0)
        self.assertEqual(dead, ["A"])
        self.assertIsNone(norm["A"])
        self.assertAlmostEqual(float(bal["B"][0]), 0.0, delta=0.5)

    def test_wide_microphone_does_not_decide(self):
        mc, lo, hi = fake(), 30, 630
        levels = lv(hi - lo, lo, {"A": [(30, 280, -20, -50)], "B": [(280, 530, -20, -50)]})
        levels["C"] = [-8.0] * (hi - lo)                        # the wide camera's mic hears everybody, loudest of all
        res = audio_follow(mc, levels, lo, hi, ShotRules(wide="C"))
        at = lambda t: next(d.camera for d in res.decisions if d.in_frame <= t < d.out_frame)
        self.assertEqual((at(100), at(400)), ("A", "B"))
        wide_s = sum(d.out_frame - d.in_frame for d in res.decisions if d.camera == "C") / FPS
        self.assertLessEqual(wide_s / ((hi - lo) / FPS), 0.35)


class Pauses(unittest.TestCase):
    def setUp(self):
        self.mc, self.lo, self.hi = fake(), 30, 630
        # A speaks 30-250, pause 250-290 (1.6 s), B speaks 290-630
        self.levels = lv(self.hi - self.lo, self.lo, {"A": [(30, 250, -20, -55)], "B": [(290, 630, -20, -55)]})

    def test_switch_lands_in_the_pause_just_before_the_next_speaker(self):
        res = audio_follow(self.mc, self.levels, self.lo, self.hi, ShotRules())
        a, b = res.decisions[0], res.decisions[1]
        self.assertEqual((a.camera, b.camera), ("A", "B"))
        self.assertTrue(250 <= a.out_frame < 290, a.out_frame)
        self.assertGreaterEqual(a.out_frame, 290 - 6)           # about 0.12 s before B starts
        self.assertEqual(res.snaps[0]["cut"] in ("in a pause", "moved into a pause"), True)

    def test_snapping_can_be_switched_off(self):
        res = audio_follow(self.mc, self.levels, self.lo, self.hi, ShotRules(snap_seconds=0))
        self.assertEqual(res.snaps, [])

    def test_no_pause_means_cut_during_speech_and_a_review_flag(self):
        levels = lv(self.hi - self.lo, self.lo, {"A": [(30, 330, -20, -55)], "B": [(330, 630, -20, -55)]})
        res = audio_follow(self.mc, levels, self.lo, self.hi, ShotRules(max_seconds=60))
        self.assertEqual(res.snaps[0]["cut"], "during speech")
        an = analyse(levels, self.lo, self.hi, FPS, wide=None)
        log = explain(res.decisions, an, wide=None, mode="audio-follow", snap_records=res.snaps)
        self.assertTrue(log[1]["review"])
        self.assertEqual(summarise(log)["cuts_during_speech"], 1)

    def test_snapping_never_breaks_the_shot_limits(self):
        res = audio_follow(self.mc, self.levels, self.lo, self.hi, ShotRules(min_seconds=2.0, max_seconds=12.0))
        for d in res.decisions:
            self.assertGreaterEqual(d.out_frame - d.in_frame, 2 * FPS)
            self.assertLessEqual(d.out_frame - d.in_frame, 12 * FPS)
        self.assertEqual(res.decisions[0].in_frame, self.lo)
        self.assertEqual(res.decisions[-1].out_frame, self.hi)
        for x, y in zip(res.decisions, res.decisions[1:]):
            self.assertEqual(x.out_frame, y.in_frame)

    def test_same_input_same_result(self):
        r1 = audio_follow(self.mc, self.levels, self.lo, self.hi, ShotRules())
        r2 = audio_follow(self.mc, self.levels, self.lo, self.hi, ShotRules())
        self.assertEqual(r1.decisions, r2.decisions)
        self.assertEqual(r1.snaps, r2.snaps)

    def test_snap_helper_moves_a_cut_from_speech_into_the_pause(self):
        an = analyse(self.levels, self.lo, self.hi, FPS, wide=None)
        runs = [[30, 262, "A"], [262, 630, "B"]]               # cut at 262: B is not speaking until 290, A stopped at 250
        out, rec = snap_to_pauses(runs, an, self.mc.ok, 50, 300, 20, 3)
        self.assertEqual(out[0][1], out[1][0])
        self.assertTrue(250 <= out[0][1] < 290)
        self.assertIn(rec[0]["cut"], ("in a pause", "moved into a pause"))

    def test_speech_spans_from_a_recogniser_replace_the_energy_map(self):
        m = spans_to_mask([(1.0, 2.0)], 0, 100, 25.0)
        self.assertEqual(int(m.sum()), 25)
        an = analyse(self.levels, self.lo, self.hi, FPS, wide=None, speech_spans={"A": [(1.2, 9.0)], "B": [(11.6, 25.0)]})
        self.assertTrue(any(ps <= 255 < pe for ps, pe in an.pauses))


class Explanation(unittest.TestCase):
    def test_every_shot_has_reason_evidence_and_confidence(self):
        mc, lo, hi = fake(), 30, 630
        levels = lv(hi - lo, lo, {"A": [(30, 250, -20, -55)], "B": [(290, 630, -20, -55)]})
        res = audio_follow(mc, levels, lo, hi, ShotRules())
        an = analyse(levels, lo, hi, FPS, wide=None)
        log = explain(res.decisions, an, wide=None, mode="audio-follow", snap_records=res.snaps)
        self.assertEqual(len(log), len(res.decisions))
        for e in log:
            self.assertTrue(e["reason"])
            self.assertTrue(0.0 <= e["confidence"] <= 1.0)
            self.assertIn("margin_db", e["evidence"])
        self.assertTrue(all(e["confidence"] >= LOW_CONFIDENCE for e in log))
        self.assertEqual(summarise(log)["to_review"], 0)

    def test_two_people_talking_over_each_other_is_flagged(self):
        mc, lo, hi = fake(), 30, 630
        # both mics at speaking level for most of A's shot
        levels = lv(hi - lo, lo, {"A": [(30, 330, -20, -55)], "B": [(60, 330, -22, -55), (330, 630, -20, -55)]})
        res = audio_follow(mc, levels, lo, hi, ShotRules())
        an = analyse(levels, lo, hi, FPS, wide=None)
        log = explain(res.decisions, an, wide=None, mode="audio-follow", snap_records=res.snaps)
        self.assertTrue(any(e["review"] for e in log))


class Cutaways(unittest.TestCase):
    def test_split_keeps_every_piece_within_the_limits_for_any_length(self):
        from newsedit_core.multicam_rules import _split_long
        for length in range(301, 1500):
            pieces = _split_long(0, length, 300, 50, 75)
            self.assertEqual((pieces[0][0], pieces[-1][1]), (0, length))
            for (a, b, _), (c, d, _) in zip(pieces, pieces[1:]):
                self.assertEqual(b, c)
            for a, b, cut in pieces:
                self.assertGreaterEqual(b - a, 50, (length, pieces))
                if not cut:
                    self.assertLessEqual(b - a, 300, (length, pieces))
            self.assertFalse(any(x[2] and y[2] for x, y in zip(pieces, pieces[1:])))

    def test_a_long_answer_is_broken_by_a_short_cutaway_to_the_listener_not_the_wide_camera(self):
        mc, lo, hi = fake(), 30, 630
        levels = lv(hi - lo, lo, {"A": [(30, 530, -20, -55)], "B": [(530, 630, -20, -55)]})      # A talks for 20 s
        levels["C"] = [-8.0] * (hi - lo)                                                           # the wide camera's mic is the loudest
        res = audio_follow(mc, levels, lo, hi, ShotRules(wide="C", snap_seconds=0))
        first = [(d.camera, round((d.out_frame - d.in_frame) / FPS, 1)) for d in res.decisions[:3]]
        self.assertEqual(first[0], ("A", 12.0))                       # the speaker, up to the longest shot
        self.assertEqual(first[1][0], "B")                            # then the listener ...
        self.assertEqual(first[1][1], 3.0)                            # ... for a short cutaway
        self.assertEqual(first[2][0], "A")                            # and back to the speaker

    def test_cutaway_length_zero_keeps_the_old_equal_pieces(self):
        mc, lo, hi = fake(), 30, 630
        levels = lv(hi - lo, lo, {"A": [(30, 630, -20, -55)]})
        res = audio_follow(mc, levels, lo, hi, ShotRules(cutaway_seconds=0, snap_seconds=0))
        self.assertGreaterEqual(len(res.decisions), 2)


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg needed")
class InterviewEndToEnd(unittest.TestCase):
    def test_cuts_follow_the_speaker_and_land_in_pauses_even_with_a_loud_wide_mic(self):
        from newsedit_core.interview import plan_interview
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            a_sp = "(between(t,0,9.7)+between(t,20.3,29.7))"
            b_sp = "(between(t,10.3,19.7)+between(t,30.3,40))"
            exprs = {"A": f"0.004+0.6*{a_sp}+0.05*{b_sp}", "B": f"0.004+0.6*{b_sp}+0.05*{a_sp}", "C": f"0.01+0.7*({a_sp}+{b_sp})"}
            for name, colour in (("A", "blue"), ("B", "red"), ("C", "green")):
                subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=c={colour}:s=640x360:r=25:d=40",
                                "-f", "lavfi", "-i", "anoisesrc=d=40:c=pink:r=48000:a=0.5", "-filter_complex",
                                f"[1:a]volume='{exprs[name]}':eval=frame[a]", "-map", "0:v", "-map", "[a]", "-t", "40", "-c:v",
                                "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(d / f"cam{name}.mp4")], check=True)
            edl, info = plan_interview("t", [str(d / f"cam{n}.mp4") for n in "ABC"], d / "cache", wide=2, insync=True)
            self.assertEqual(info["mode"], "audio-follow")
            log = info["decisions"]
            self.assertEqual([e["camera"].replace("cam", "") for e in log], ["A", "B", "A", "B"])
            self.assertEqual(info["checks"]["cuts_during_speech"], 0)
            self.assertEqual(info["checks"]["cuts_in_pause"], 3)
            self.assertEqual(info["checks"]["to_review"], 0)
            for e, spoken_from in zip(log[1:], (10.3, 20.3, 30.3)):
                self.assertLessEqual(abs(e["from_s"] - spoken_from), 0.3)   # just before the new speaker starts
                self.assertLess(e["from_s"], spoken_from)
            self.assertTrue(any("checks:" in n for n in info["notes"]))


if __name__ == "__main__":
    unittest.main()
