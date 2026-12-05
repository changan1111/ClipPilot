"""Light local speech timing: the model licence gate, light models only, gaps between words, and its use on doubtful interview cuts."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from newsedit_core import ShotRules, audio_follow
from newsedit_core import words as W
from newsedit_core.editintel import refine_with_words, union_gaps
from tests.test_editintel import lv
from tests.test_multicam_rules import fake

FPS = 25.0


class LicenceGate(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dir = Path(self._t.name)
        self._env = mock.patch.dict(os.environ, {"NEWSEDIT_MODELS": str(self.dir)})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._t.cleanup()

    @staticmethod
    def fake_download(licence):
        def go(repo_id, local_dir):
            d = Path(local_dir)
            d.mkdir(parents=True, exist_ok=True)
            (d / "model.bin").write_bytes(b"x")
            (d / "README.md").write_text(f"---\nlanguage: en\nlicense: {licence}\n---\n# model\n" if licence else "# no front matter\n")
        return go

    def test_card_licence_is_read_from_the_front_matter(self):
        self.assertEqual(W.card_licence("---\nlicense: MIT\ntags: [a]\n---\nbody"), "mit")
        self.assertEqual(W.card_licence("---\nlicense: 'apache-2.0'\n---\n"), "apache-2.0")
        self.assertIsNone(W.card_licence("no front matter"))
        self.assertIsNone(W.card_licence("---\ntags: [a]\n---\n"))

    def test_a_permissive_model_is_kept_and_the_check_is_recorded(self):
        path = W.fetch_model("base", download=self.fake_download("mit"))
        self.assertTrue(W.model_present("base"))
        self.assertIn("mit", (path / "LICENCE_CHECK.txt").read_text())

    def test_a_non_commercial_model_is_refused_and_removed(self):
        with self.assertRaises(W.ModelLicenceError):
            W.fetch_model("base", download=self.fake_download("cc-by-nc-4.0"))
        self.assertFalse(W.model_path("base").exists())

    def test_a_model_with_no_licence_on_its_card_is_refused(self):
        with self.assertRaises(W.ModelLicenceError):
            W.fetch_model("base", download=self.fake_download(None))
        self.assertFalse(W.model_present("base"))

    def test_only_light_models_are_offered(self):
        for big in ("large-v3", "medium", "turbo"):
            with self.assertRaises(W.WordsError):
                W.fetch_model(big, download=self.fake_download("mit"))
        with mock.patch.dict(os.environ, {"NEWSEDIT_WORD_MODEL": "large-v3"}):
            with self.assertRaises(W.WordsError):
                W.model_name()

    def test_availability_follows_the_switch_the_library_and_the_model(self):
        with mock.patch.dict(os.environ, {"NEWSEDIT_WORDS": "off"}):
            self.assertFalse(W.available())
            self.assertIn("switched off", W.why_unavailable())
        with mock.patch.object(W, "library_present", return_value=False):
            self.assertIn("not installed", W.why_unavailable())
        with mock.patch.object(W, "library_present", return_value=True):
            self.assertIn("not downloaded", W.why_unavailable())
            W.fetch_model("base", download=self.fake_download("apache-2.0"))
            self.assertTrue(W.available())
            self.assertEqual(W.why_unavailable(), "")


class Gaps(unittest.TestCase):
    def test_gaps_between_words_inside_the_window_only(self):
        words = [(10.0, 10.4), (10.45, 11.0), (11.6, 12.0)]
        self.assertEqual(union_gaps(words, 9.5, 12.5, 0.06), [(11.0, 11.6)])          # 10.4-10.45 is too short; edges are not gaps

    def test_overlapping_speakers_leave_no_gap(self):
        self.assertEqual(union_gaps([(10.0, 11.5), (11.0, 12.0)], 9.5, 12.5, 0.06), [])


class DoubtfulCuts(unittest.TestCase):
    def setUp(self):
        self.mc, self.lo, self.hi = fake(), 30, 630
        # A speaks 30-330, B speaks 330-630: no pause, so the switch can only fall during speech
        self.levels = lv(self.hi - self.lo, self.lo, {"A": [(30, 330, -20, -55)], "B": [(330, 630, -20, -55)]})

    def run_with(self, words, **kw):
        calls = []

        def refine(runs, records, ok, min_f, max_f, fps):
            def words_for(a, b, f0, f1):
                calls.append((a, b, f0, f1))
                return words
            return refine_with_words(runs, records, fps, ok, min_f, max_f, words_for, **kw)
        res = audio_follow(self.mc, self.levels, self.lo, self.hi, ShotRules(max_seconds=60), refine)
        return res, calls

    def test_the_switch_moves_into_the_gap_between_words_just_before_the_next_word(self):
        # words say A finishes at 13.0 s and B starts at 13.5 s (the energy said 13.2 s: no pause, so it was during speech)
        res, calls = self.run_with([(12.0, 13.0), (13.5, 14.5)])
        self.assertEqual(len(calls), 1)
        self.assertEqual(res.snaps[0]["cut"], "between words (speech timing)")
        self.assertEqual(res.words, {"checked": 1, "moved": 1, "no_gap": 0})
        cut = res.decisions[0].out_frame
        self.assertEqual(cut, res.decisions[1].in_frame)
        self.assertTrue(13.0 * FPS <= cut < 13.5 * FPS)
        self.assertGreaterEqual(cut, round((13.5 - 0.05) * FPS) - 1)

    def test_no_words_or_no_gap_leaves_the_cut_flagged(self):
        for words in ([], [(12.0, 14.5)]):
            res, _ = self.run_with(words)
            self.assertEqual(res.snaps[0]["cut"], "during speech")
            self.assertEqual(res.words["moved"], 0)

    def test_a_gap_too_far_from_the_cut_is_not_used(self):
        res, _ = self.run_with([(9.0, 9.5), (9.8, 14.0), (16.0, 17.0)], reach_s=1.0)       # gaps at 9.5-9.8 and 14.0-16.0
        self.assertEqual(res.snaps[0]["cut"], "during speech")

    def test_shot_limits_still_hold(self):
        res, _ = self.run_with([(12.0, 13.0), (13.5, 14.5)])
        for d in res.decisions:
            self.assertGreaterEqual(d.out_frame - d.in_frame, 2 * 25)
        self.assertEqual(res.decisions[0].in_frame, self.lo)
        self.assertEqual(res.decisions[-1].out_frame, self.hi)

    def test_cuts_already_in_a_pause_are_not_sent_to_the_model(self):
        levels = lv(self.hi - self.lo, self.lo, {"A": [(30, 250, -20, -55)], "B": [(290, 630, -20, -55)]})
        calls = []
        audio_follow(self.mc, levels, self.lo, self.hi, ShotRules(max_seconds=60),
                     lambda *a: calls.append(a) or (a[0], a[1], {"checked": 0}))
        self.assertEqual(calls, [])                                                    # nothing to look at: the model is never loaded

    def test_a_failing_model_never_stops_the_plan(self):
        def boom(*a):
            raise W.WordsError("model broke")
        res = audio_follow(self.mc, self.levels, self.lo, self.hi, ShotRules(max_seconds=60), boom)
        self.assertTrue(res.decisions)
        self.assertTrue(any("speech timing could not be used" in n for n in res.notes))
        self.assertEqual(res.snaps[0]["cut"], "during speech")


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg needed")
class InterviewWiring(unittest.TestCase):
    def make(self, d):
        a_sp, b_sp = "between(t,0,20)", "between(t,20,40)"                             # abrupt change at 20 s: no pause
        exprs = {"A": f"0.004+0.6*{a_sp}+0.05*{b_sp}", "B": f"0.004+0.6*{b_sp}+0.05*{a_sp}", "C": f"0.01+0.7*({a_sp}+{b_sp})"}
        for name, colour in (("A", "blue"), ("B", "red"), ("C", "green")):
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=c={colour}:s=640x360:r=25:d=40",
                            "-f", "lavfi", "-i", "anoisesrc=d=40:c=pink:r=48000:a=0.5", "-filter_complex",
                            f"[1:a]volume='{exprs[name]}':eval=frame[a]", "-map", "0:v", "-map", "[a]", "-t", "40", "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", "-c:a", "aac", str(d / f"cam{name}.mp4")], check=True)
        return [str(d / f"cam{n}.mp4") for n in "ABC"]

    def test_doubtful_cut_is_looked_at_and_the_result_is_reported(self):
        from newsedit_core.interview import plan_interview
        with tempfile.TemporaryDirectory() as d:
            files = self.make(Path(d))
            seen = []

            def transcribe(audio):                                                      # a stand-in for the model
                seen.append(len(audio))
                return [W.Word(0.2, 1.4, "a", 0.9), W.Word(1.9, 2.8, "b", 0.9)]          # a gap 1.4-1.9 s into the 3 s window
            edl, info = plan_interview("t", files, Path(d) / "cache", wide=2, insync=True, transcribe=transcribe)
            self.assertTrue(seen)
            self.assertEqual(info["words"]["checked"], 1)
            self.assertTrue(any("speech timing" in n for n in info["notes"]))
            self.assertEqual(info["checks"]["cuts_during_speech"] + info["checks"]["cuts_between_words"], 1)

    def test_when_speech_timing_is_off_the_cut_stays_flagged_and_the_reason_is_said(self):
        from newsedit_core.interview import plan_interview
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"NEWSEDIT_WORDS": "off"}):
            files = self.make(Path(d))
            edl, info = plan_interview("t", files, Path(d) / "cache", wide=2, insync=True)
            self.assertEqual(info["words"], {})
            self.assertTrue(any("switched off" in n and "stay flagged" in n for n in info["notes"]))
            self.assertEqual(info["checks"]["cuts_during_speech"], 1)
            self.assertGreaterEqual(info["checks"]["to_review"], 1)


if __name__ == "__main__":
    unittest.main()
