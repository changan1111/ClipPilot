import json
import subprocess
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

import numpy as np

from newsedit_core import (EDL, PlanError, ProbeError, RenderError, conform, conform_audio, conform_for_audio,
                           lag_to_shift_samples, render, sync_review, window_peaks)
from newsedit_core import syncreview as sr_mod
from newsedit_core.config import RenderProfile
from newsedit_core.plan import Segment, merge_touching
from newsedit_core.sync import SyncError, gcc_phat
from tests.golden import make_scratch_picture, make_sound_recording


def pcm(path, start=0.0, seconds=None):
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start), "-i", str(path), "-map", "0:a:0", "-ac", "1",
           "-ar", "8000", "-f", "s16le"] + (["-t", str(seconds)] if seconds else []) + ["-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    return np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768


class PlanAudioSource(unittest.TestCase):
    def edl(self):
        e = EDL("t", Fraction(25))
        e.sources = {"A": {"key": "ka", "path": "a.mp4"}, "S": {"key": "ks", "path": "s.wav", "kind": "audio"}}
        return e

    def test_roundtrip_and_old_files_still_load(self):
        e = self.edl()
        e.add_ranges("A", [(0, 50)], audio_shift_samples=1000, audio_source="S")
        e.add_ranges("A", [(60, 70)])
        d = e.to_dict()
        self.assertEqual(d["segments"][0]["audio_source"], "S")
        self.assertNotIn("audio_source", d["segments"][1])               # old shape for ordinary segments
        back = EDL.from_dict(json.loads(json.dumps(d)))
        self.assertEqual(back.segments, e.segments)
        self.assertEqual(back.segments[0].sound, "S")
        self.assertEqual(back.segments[1].sound, "A")

    def test_unknown_audio_source_is_refused(self):
        with self.assertRaises(PlanError):
            self.edl().add_ranges("A", [(0, 50)], audio_source="nope")

    def test_audio_only_source_cannot_carry_picture(self):
        e = self.edl()
        e.segments.append(Segment("S", 0, 10))
        with self.assertRaises(PlanError) as cm:
            e.validate()
        self.assertIn("no picture", str(cm.exception))

    def test_sound_clip_must_cover_the_picture(self):
        e = self.edl()
        e.add_ranges("A", [(0, 100)], audio_shift_samples=48000, audio_source="S")     # needs 1 s to 5 s
        e.validate({"A": 200}, {"A": 480000, "S": 5 * 48000}, 48000)
        with self.assertRaises(PlanError) as cm:
            e.validate({"A": 200}, {"A": 480000, "S": 4 * 48000}, 48000)
        self.assertIn("does not cover", str(cm.exception))
        e.segments[0] = Segment("A", 0, 100, -100, "S")
        with self.assertRaises(PlanError):
            e.validate({"A": 200}, {"A": 480000, "S": 10 * 48000}, 48000)

    def test_segments_with_different_sound_are_not_merged(self):
        a, b = Segment("A", 0, 10, 0, None), Segment("A", 10, 20, 0, "S")
        self.assertEqual(len(merge_touching([a, b])), 2)
        self.assertEqual(len(merge_touching([Segment("A", 0, 10, 5, "S"), Segment("A", 10, 20, 5, "S")])), 1)


class SyncEditTests(unittest.TestCase):
    LAG = 0.72

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        cls.pic, cls.wav = cls.root / "pic.mp4", cls.root / "rec.wav"
        make_scratch_picture(cls.pic)
        make_sound_recording(cls.wav, lag=cls.LAG)
        cls.cache = cls.root / "cache"
        cls.a = conform(cls.pic, cls.cache)
        cls.s = conform_for_audio(cls.wav, cls.cache)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    # --- audio-only conform ------------------------------------------------------------

    def test_audio_clip_is_conformed_and_cached(self):
        self.assertEqual(self.s.manifest["kind"], "audio")
        self.assertEqual(self.s.conformed.name, "conformed.wav")
        self.assertIsNone(self.s.proxy)
        again = conform_audio(self.wav, self.cache)
        self.assertTrue(again.cache_hit)
        self.assertEqual(again.directory, self.s.directory)

    def test_clip_with_picture_takes_the_normal_route(self):
        r = conform_for_audio(self.pic, self.cache)
        self.assertEqual(r.conformed.name, "conformed.mov")
        self.assertTrue(r.cache_hit)

    def test_file_without_sound_is_refused(self):
        silent = self.root / "silent.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=d=1",
                        "-pix_fmt", "yuv420p", str(silent)], check=True)
        with self.assertRaises(ProbeError):
            conform_for_audio(silent, self.cache)

    # --- review data ----------------------------------------------------------------------

    def test_review_finds_the_offset(self):
        d = sync_review(self.a, self.s)
        json.dumps(d)                                                   # plain JSON, ready for the browser
        self.assertAlmostEqual(d["lag_seconds"], self.LAG, delta=0.002)
        self.assertEqual(d["lag_frames"], 18)
        self.assertTrue(d["confident"] and not d["needs_review"])
        self.assertEqual(len(d["overview"]["reference"]), sr_mod.OVERVIEW_BUCKETS)
        self.assertEqual(len(d["overview"]["target"]), sr_mod.OVERVIEW_BUCKETS)
        self.assertAlmostEqual(d["reference_seconds"], 8.0, delta=0.05)
        self.assertAlmostEqual(d["target_seconds"], 8.0 + self.LAG, delta=0.05)
        lo, hi = d["overlap"]
        self.assertAlmostEqual(lo, 0.0, delta=0.01)
        self.assertAlmostEqual(hi, 8.0, delta=0.05)
        self.assertEqual(d["coverage_note"], "")
        self.assertTrue(lo <= d["focus"] <= hi)
        self.assertEqual(d["candidates"][0]["lag_frames"], 18)

    def test_sound_recorded_earlier_gives_a_negative_offset_and_a_coverage_note(self):
        early = self.root / "early.wav"
        make_sound_recording(early, lag=-1.5)
        d = sync_review(self.a, conform_audio(early, self.cache))
        self.assertAlmostEqual(d["lag_seconds"], -1.5, delta=0.002)
        self.assertGreater(d["overlap"][0], 1.4)                       # picture-clip time 0 to 1.5 s has no sound
        self.assertIn("covers only", d["coverage_note"])

    def test_unrelated_sound_is_flagged_for_review(self):
        other = self.root / "other.wav"
        make_sound_recording(other, lag=0.2, seed=99)
        d = sync_review(self.a, conform_audio(other, self.cache))
        self.assertTrue(d["needs_review"])
        self.assertFalse(d["confident"])
        self.assertGreaterEqual(len(d["candidates"]), 2)

    def test_window_peaks(self):
        w = window_peaks(self.a.sync_audio, 1.0, 2.0, 100)
        self.assertEqual(len(w["peaks"]), 100)
        self.assertTrue(all(-100 <= lo <= hi <= 100 for lo, hi in w["peaks"]))
        self.assertTrue(any(hi > 5 for _, hi in w["peaks"]))
        beyond = window_peaks(self.a.sync_audio, 7.9, 2.0, 100)["peaks"]
        self.assertEqual(beyond[-1], [0, 0])                            # past the end of the clip
        for args in ((1, 0, 100), (1, 601, 100), (1, 2, 5), (float("nan"), 2, 100), (1, 2, 99999)):
            with self.assertRaises(SyncError):
                window_peaks(self.a.sync_audio, *args)

    def test_very_long_clips_are_refused(self):
        with mock.patch.object(sr_mod, "MAX_SYNC_SECONDS", 3.0):
            with self.assertRaises(SyncError):
                sync_review(self.a, self.s)

    # --- rendering with the separate sound -------------------------------------------------

    def render_with(self, ranges, lag=None, name="out", **kw):
        e = EDL("t", Fraction(25))
        e.add_source("A", self.a)
        e.add_source("S", self.s)
        shift = lag_to_shift_samples(self.LAG if lag is None else lag)
        e.add_ranges("A", ranges, total_frames=200, audio_shift_samples=shift, audio_source="S")
        out = self.root / f"{name}.mp4"
        return e, out, render(e, self.cache, out, **kw)

    def test_output_uses_the_separate_sound_lined_up_with_the_picture(self):
        e, out, r = self.render_with([(25, 125), (150, 190)], profile=RenderProfile(loudness_target=None))   # this test reads absolute levels
        self.assertEqual(r.actual_frames, 140)
        self.assertIn("sound from S", r.report)
        got = pcm(out)
        want = np.concatenate((pcm(self.pic, 1.0, 4.0), pcm(self.pic, 6.0, 1.6)))
        n = min(len(got), len(want))
        res = gcc_phat(want[:n], got[:n], 8000, max_lag_s=0.5)
        self.assertAlmostEqual(res.lag_seconds, 0.0, delta=0.002)        # in sync with the picture's own sound
        self.assertTrue(res.confident)
        own = self.root / "own.mp4"                                      # same cuts, the picture's own sound
        e2 = EDL("t", Fraction(25))
        e2.add_source("A", self.a)
        e2.add_ranges("A", [(25, 125), (150, 190)], total_frames=200)
        render(e2, self.cache, own, profile=RenderProfile(loudness_target=None))
        rms = lambda x: float(np.sqrt(np.mean(x[: 8000 * 3] ** 2)))
        self.assertAlmostEqual(rms(got) / rms(pcm(own)), 0.5, delta=0.06)  # it is the quieter separate recording

    def test_wrong_offset_is_audibly_wrong(self):
        _, out, _ = self.render_with([(25, 125)], lag=0.72 + 0.2, name="wrong")
        want = pcm(self.pic, 1.0, 4.0)
        got = pcm(out)
        n = min(len(got), len(want))
        self.assertAlmostEqual(gcc_phat(want[:n], got[:n], 8000, max_lag_s=1.0).lag_seconds, -0.2, delta=0.003)

    def test_sound_that_does_not_cover_the_picture_stops_the_render(self):
        e = EDL("t", Fraction(25))
        e.add_source("A", self.a)
        e.add_source("S", self.s)
        e.add_ranges("A", [(0, 100)], total_frames=200, audio_shift_samples=lag_to_shift_samples(-1.0), audio_source="S")
        with self.assertRaises(RenderError) as cm:
            render(e, self.cache, self.root / "bad.mp4")
        self.assertIn("does not cover", str(cm.exception))

    def test_smart_render_still_works_with_separate_sound(self):
        _, out, r = self.render_with([(0, 150)], name="smart", profile=RenderProfile(smart=True, smart_min_copy_frames=25))
        self.assertEqual(r.actual_frames, 150)
        got, want = pcm(out), pcm(self.pic, 0.0, 6.0)
        n = min(len(got), len(want))
        self.assertAlmostEqual(gcc_phat(want[:n], got[:n], 8000, max_lag_s=0.5).lag_seconds, 0.0, delta=0.002)


if __name__ == "__main__":
    unittest.main()
