import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from newsedit_core import (Decision, EDL, MultiCam, MultiCamError, conform, conform_for_audio, render, sync_sources,
                           verify)
from newsedit_core.proc import run
from newsedit_core.sync import sync_wavs
from tests.golden import MULTICAM_SET, RECORDER, make_cam, make_recorder

EXPECTED_LAG_SAMPLES = {"B": -57600, "C": 39840, "R": 34560}        # lag seconds * 48000


def frame_codes(path):
    """(timeline frame mod 100, camera index) for every frame, read back from luma and blue chroma."""
    res = run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v:0",
               "-vf", "scale=8:8:flags=area,format=yuv420p", "-f", "rawvideo", "-"], 120, text=False)
    d, out = res.stdout, []
    for i in range(len(d) // 96):
        f = d[i * 96:(i + 1) * 96]
        y, u = sum(f[:64]) / 64, sum(f[64:80]) / 16
        out.append((round((y - 16) / 2) % 100, round((u - 64) / 40)))
    return out


class MultiCamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        cls.cache = cls.root / "cache"
        res = {}
        for name, kw in MULTICAM_SET.items():
            make_cam(cls.root / f"{name}.mp4", **kw)
            res[name] = conform(cls.root / f"{name}.mp4", cls.cache)
        make_recorder(cls.root / "R.wav", **RECORDER)
        res["R"] = conform_for_audio(cls.root / "R.wav", cls.cache)
        cls.res = res

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def project(self, synced=True) -> MultiCam:
        from newsedit_core import ProjectConfig
        cfg = ProjectConfig()
        mc = MultiCam("test", cfg.fps)
        mc.add_source("A", self.res["A"], cfg, reference=True)
        mc.add_source("B", self.res["B"], cfg)
        mc.add_source("C", self.res["C"], cfg)
        mc.add_source("R", self.res["R"], cfg, audio=True)
        if synced:
            reviews = sync_sources(self.res["A"], {k: self.res[k] for k in "BCR"})
            for k, r in reviews.items():
                mc.apply_sync(k, r)
        return mc

    def test_each_source_is_synced_to_the_reference(self):
        mc = self.project()
        for k, want in EXPECTED_LAG_SAMPLES.items():
            s = mc.sources[k]
            self.assertTrue(s.confirmed, f"{k} should be a confident match")
            self.assertLess(abs(s.offset_samples - want), 96, f"{k}: {s.offset_samples} vs {want} (96 samples = 2 ms)")
        self.assertEqual(mc.audio, "R")
        self.assertEqual((mc.offset_frames("B"), mc.offset_frames("C")), (-30, 21))     # 0.83 s = 20.75 frames -> 21

    def test_coverage_follows_the_offsets(self):
        mc = self.project()
        self.assertEqual(mc.picture_coverage("A"), (0, 250))
        self.assertEqual(mc.picture_coverage("B"), (30, 230))
        self.assertEqual(mc.picture_coverage("C"), (-21, 229))
        lo, hi = mc.audio_coverage()
        self.assertEqual((lo, hi), (-18, 282))
        self.assertEqual(mc.timeline_range(), (-18, 250))      # sound from -18 (recorder), camera C from -21
        self.assertEqual(mc.cameras_covering(10, 100), ["A", "C"])          # B has no picture before frame 30
        self.assertEqual(mc.cameras_covering(40, 100), ["A", "B", "C"])

    def test_compile_gives_an_ordinary_edl_with_exact_sound_placement(self):
        mc = self.project()
        mc.set_offset("R", 34560, confirm=True)                         # exact, so the numbers below are exact
        mc.set_offset("C", 39840, confirm=True)
        edl = mc.compile([Decision(0, 50, "A"), Decision(50, 100, "B"), Decision(100, 150, "C"), Decision(150, 200, "A")])
        self.assertEqual([(s.source, s.in_frame, s.out_frame) for s in edl.segments],
                         [("A", 0, 50), ("B", 20, 70), ("C", 121, 171), ("A", 150, 200)])
        for s in edl.segments:
            self.assertEqual(s.audio_source, "R")
        c = edl.segments[2]
        self.assertEqual(c.audio_shift_samples, 1920 * 100 + 34560 - 1920 * 121)   # sound stays where the recorder has it
        self.assertEqual(edl.sources["R"].get("kind"), "audio")
        self.assertEqual(EDL.from_dict(edl.to_dict()).total_frames, 200)

    def test_same_camera_neighbours_become_one_segment(self):
        mc = self.project()
        edl = mc.compile([Decision(0, 40, "A"), Decision(40, 90, "A", "auto"), Decision(90, 120, "C")])
        self.assertEqual(len(edl.segments), 2)
        self.assertEqual((edl.segments[0].in_frame, edl.segments[0].out_frame), (0, 90))

    def test_rendered_programme_shows_the_right_camera_at_the_right_moment_with_the_right_sound(self):
        mc = self.project()
        edl = mc.compile([Decision(0, 50, "A"), Decision(50, 100, "B"), Decision(100, 150, "C"), Decision(150, 200, "A")])
        out = self.root / "multi.mp4"
        r = render(edl, self.cache, out)
        self.assertEqual((r.planned_frames, r.actual_frames), (200, 200))
        want = [(t % 100, cam) for t, cam in
                [(t, 0 if t < 50 else 1 if t < 100 else 2 if t < 150 else 0) for t in range(200)]]
        self.assertEqual(frame_codes(out), want)
        self.assertTrue(verify(out, 200, rules=None).checks)             # it is a normal file the verifier can read
        wav = self.root / "multi.wav"
        run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(out), "-vn", "-ac", "1", "-ar", "8000",
             "-c:a", "pcm_s16le", str(wav)], 60)
        s = sync_wavs(self.res["A"].sync_audio, wav)                    # the sound is the timeline's sound from 0
        self.assertTrue(s.confident)
        self.assertLess(abs(s.lag_seconds), 0.003)

    def test_unconfirmed_sources_cannot_go_on_air(self):
        mc = self.project(synced=False)
        with self.assertRaises(MultiCamError) as cm:
            mc.compile([Decision(0, 50, "A")])
        self.assertIn("R", str(cm.exception))
        mc.confirm("R")
        mc.compile([Decision(0, 50, "A")])                              # the reference needs no sync

    def test_hand_changes_to_an_unsure_match_need_confirming_again(self):
        mc = self.project()
        mc.sources["B"].sync["confident"] = False                       # as if the automatic match had been doubtful
        mc.set_offset("B", -57000)
        self.assertFalse(mc.sources["B"].confirmed)
        with self.assertRaises(MultiCamError):
            mc.compile([Decision(60, 90, "B")])
        mc.set_offset("B", -57000, confirm=True)
        mc.compile([Decision(60, 90, "B")])
        with self.assertRaises(MultiCamError):
            mc.set_offset("A", 5)                                       # the reference is fixed

    def test_bad_decisions_are_refused_with_a_reason(self):
        mc = self.project()
        bad = {
            "overlap": [Decision(0, 60, "A"), Decision(50, 90, "C")],
            "before the camera started": [Decision(0, 50, "B")],
            "after the camera stopped": [Decision(200, 240, "B")],
            "unknown camera": [Decision(0, 50, "Z")],
            "sound only": [Decision(0, 50, "R")],
            "empty range": [Decision(10, 10, "A")],
            "past the sound": [Decision(0, 300, "A")],
        }
        for why, d in bad.items():
            with self.assertRaises(MultiCamError, msg=why):
                mc.compile(d)
        with self.assertRaises(MultiCamError):
            mc.compile([])

    def test_project_saves_and_loads_unchanged(self):
        mc = self.project()
        mc.decisions = [Decision(0, 50, "A", "auto"), Decision(50, 100, "C", "manual")]
        p = self.root / "p.mcam.json"
        mc.save(p)
        back = MultiCam.load(p)
        self.assertEqual(back.to_dict(), mc.to_dict())
        self.assertEqual(back.compile().to_dict(), mc.compile().to_dict())
        self.assertEqual([x.name for x in self.root.glob("p.mcam.json*")], ["p.mcam.json"])
        p.write_text("{not json")
        with self.assertRaises(MultiCamError):
            MultiCam.load(p)
        p.write_text('{"version": 99}')
        with self.assertRaises(MultiCamError):
            MultiCam.load(p)


if __name__ == "__main__":
    unittest.main()
