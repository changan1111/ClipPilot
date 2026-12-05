import subprocess
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

import numpy as np

from newsedit_core import EDL, conform, render
import importlib
from newsedit_core.config import ProjectConfig, RenderProfile, VerifyProfile
from newsedit_core.render import make_smart_chunks
from newsedit_core.verify import verify
from tests.golden import make_long_ids

render_mod = importlib.import_module("newsedit_core.render")


def frame_ids(path) -> list[int]:
    """Frame number written into every picture by make_long_ids."""
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v:0", "-f", "rawvideo",
                          "-pix_fmt", "yuv420p", "-"], capture_output=True).stdout
    size, out = 64 * 64 * 3 // 2, []
    for i in range(len(raw) // size):
        f = np.frombuffer(raw[i * size:(i + 1) * size], np.uint8)
        out.append(round((f[:4096].mean() - 16) / 2) % 100 + 100 * round((f[4096:5120].mean() - 64) / 48))
    return out


def wanted(edl) -> list[int]:
    return [n for s in edl.segments for n in range(s.in_frame, s.out_frame)]


class SmartChunks(unittest.TestCase):
    def edl(self, ranges, total=300):
        e = EDL("t", Fraction(25))
        e.add_source("A", mock.Mock(manifest={"key": "k", "source": "x.mp4"}))
        e.add_ranges("A", ranges, total_frames=total)
        return e

    KF = {"A": list(range(0, 300, 25))}

    def test_whole_gops_are_copied_and_edges_encoded(self):
        ch = make_smart_chunks(self.edl([(7, 130)]), RenderProfile(), self.KF, {"A": 300})
        self.assertEqual([(c.mode, c.in_frame, c.length) for c in ch],
                         [("encode", 7, 18), ("copy", 25, 100), ("encode", 125, 5)])
        self.assertEqual([c.index for c in ch], [0, 1, 2])

    def test_cuts_on_keyframes_need_no_encoding(self):
        ch = make_smart_chunks(self.edl([(25, 100)]), RenderProfile(), self.KF, {"A": 300})
        self.assertEqual([(c.mode, c.in_frame, c.length) for c in ch], [("copy", 25, 75)])

    def test_running_to_the_end_of_the_master_is_copied(self):
        ch = make_smart_chunks(self.edl([(160, 300)]), RenderProfile(), self.KF, {"A": 300})
        self.assertEqual([(c.mode, c.in_frame, c.length) for c in ch], [("encode", 160, 15), ("copy", 175, 125)])

    def test_short_segments_are_just_encoded(self):
        ch = make_smart_chunks(self.edl([(10, 60), (100, 130)]), RenderProfile(), self.KF, {"A": 300})
        self.assertTrue(all(c.mode == "encode" for c in ch))
        self.assertEqual(sum(c.length for c in ch), 80)

    def test_long_encode_runs_are_still_split(self):
        ch = make_smart_chunks(self.edl([(1, 20)]), RenderProfile(chunk_frames=8), self.KF, {"A": 300})
        self.assertEqual([c.length for c in ch], [8, 8, 3])


class SmartRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        make_long_ids(cls.root / "long.mp4")
        cls.cache = cls.root / "cache"
        cls.res = conform(cls.root / "long.mp4", cls.cache)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def edl(self, ranges):
        e = EDL("t", Fraction(25))
        e.add_source("A", self.res)
        e.add_ranges("A", ranges, total_frames=300)
        return e

    def go(self, ranges, name, **prof):
        e = self.edl(ranges)
        out = self.root / f"{name}.mp4"
        return e, out, render(e, self.cache, out, profile=RenderProfile(smart=True, **prof))

    def test_frames_are_exactly_those_planned(self):
        e, out, r = self.go([(7, 130), (140, 141), (160, 300)], "mixed")
        self.assertEqual(frame_ids(out), wanted(e))
        self.assertEqual(r.copied_frames, 225)
        self.assertEqual(r.smart_note, "")
        self.assertIn("225 of 264 frames copied", r.report)
        self.assertIn("Smart render", (self.root / "mixed.qc.txt").read_text())

    def test_same_picture_as_a_normal_render(self):
        e, out, _ = self.go([(7, 130), (160, 300)], "cmp")
        normal = self.root / "cmp_normal.mp4"
        render(e, self.cache, normal)
        self.assertEqual(frame_ids(out), frame_ids(normal))

    def test_cuts_exactly_on_keyframes(self):
        e, out, r = self.go([(25, 100), (150, 275)], "onkf")
        self.assertEqual(frame_ids(out), wanted(e))
        self.assertEqual(r.copied_frames, 200)

    def test_output_passes_verification(self):
        e, out, _ = self.go([(7, 130), (160, 300)], "ver")
        rep = verify(out, e.total_frames, rules=VerifyProfile(loudness_severity="warn"))
        self.assertTrue(rep.passed, rep.report())
        self.assertTrue(any("decod" in c.name.lower() for c in rep.checks))

    def test_audio_is_unaffected_by_copying(self):
        from tests.test_render import tone_onsets
        e, out, _ = self.go([(7, 130), (160, 300)], "aud")
        normal = self.root / "aud_normal.mp4"
        render(e, self.cache, normal)
        a, b = tone_onsets(out), tone_onsets(normal)
        self.assertEqual(len(a), len(b))
        for x, y in zip(a, b):
            self.assertAlmostEqual(x, y, delta=0.002)

    # --- falling back safely ----------------------------------------------------------

    def fallback(self, name, expect, ranges=((7, 130), (160, 300)), **prof):
        e, out, r = self.go(list(ranges), name, **prof)
        self.assertEqual(r.copied_frames, 0)
        self.assertIn(expect, r.smart_note)
        self.assertIn("rendered normally", r.smart_note)
        self.assertEqual(frame_ids(out), wanted(e))                 # still a correct render
        self.assertIn("Smart render   : not used", r.report)
        return r

    def test_different_gop_size_falls_back(self):
        self.fallback("gop", "GOP", gop=50)

    def test_nothing_long_enough_to_copy_falls_back(self):
        self.fallback("short", "no run of whole GOPs", ranges=((10, 60), (100, 130)))

    def test_open_gop_master_falls_back(self):
        real = render_mod.stream_params

        def open_gop(path):
            return {**real(path), "closed_gop": False}
        with mock.patch.object(render_mod, "stream_params", open_gop):
            self.fallback("open", "closed GOPs")

    def test_mismatched_parameter_sets_fall_back(self):
        real = render_mod._plan_smart

        def wrong_preset(*a):
            chunks, prof = real(*a)
            from dataclasses import replace
            return chunks, replace(prof, preset="fast")          # the PPS then differs from the master's
        with mock.patch.object(render_mod, "_plan_smart", wrong_preset):
            self.fallback("pps", "different stream parameters")

    def test_unclean_decode_falls_back(self):
        with mock.patch.object(render_mod, "_check_decodes",
                               side_effect=render_mod._SmartFallback("the joined video does not decode cleanly: x")):
            self.fallback("dec", "does not decode cleanly")

    def test_smart_off_by_default(self):
        e = self.edl([(7, 130), (160, 300)])
        r = render(e, self.cache, self.root / "plain.mp4")
        self.assertEqual((r.copied_frames, r.smart_note), (0, ""))
        self.assertNotIn("Smart render", r.report)

    def test_work_dir_is_cleaned_after_success_and_fallback(self):
        e = self.edl([(7, 130), (160, 300)])
        work = self.root / "work1"
        render(e, self.cache, self.root / "w.mp4", profile=RenderProfile(smart=True), work_dir=work)
        self.assertFalse(work.exists())


class SmartJob(unittest.TestCase):
    def test_programme_job_with_smart_render_delivers(self):
        from newsedit_core import JobStore, Runner, RunnerConfig
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            make_long_ids(root / "long.mp4")
            res = conform(root / "long.mp4", root / "cache")
            e = EDL("job", Fraction(25))
            e.add_source("A", res)
            e.add_ranges("A", [(7, 130), (160, 300)], total_frames=300)
            e.save(root / "edl.json")
            play = root / "play"
            play.mkdir()
            store = JobStore(root / "q.db")
            runner = Runner(store, RunnerConfig(poll=0.05, retry_delay=0.0, work_root=str(root / "work"),
                                                flush_interval=3600, min_free_bytes=0)).start()
            try:
                j = store.submit("programme", {
                    "edl": str(root / "edl.json"), "out": str(root / "out" / "p.mp4"), "cache": str(root / "cache"),
                    "dest": str(play), "staging": str(root / "stg"), "render": {"smart": True},
                    "rules": {"loudness_severity": "warn"},
                    "delivery": {"retries": 0, "retry_delay": 0.0, "free_space_margin": 0}})
                self.assertTrue(runner.run_until_idle(180))
            finally:
                runner.stop()
            job = store.get(j)
            self.assertEqual(job["state"], "done", job["error"])
            self.assertEqual(store.step_result(j, "render")["copied_frames"], 225)
            self.assertEqual(frame_ids(play / "p.mp4"), wanted(e))


class NtscSmart(unittest.TestCase):
    def test_29_97_project(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            cfg = ProjectConfig(fps=Fraction(30000, 1001))
            make_long_ids(root / "n.mp4", frames=300, rate="30000/1001")
            res = conform(root / "n.mp4", root / "cache", cfg)
            e = EDL("n", cfg.fps)
            e.add_source("A", res)
            e.add_ranges("A", [(7, 130), (160, 290)], total_frames=300)
            out = root / "n_out.mp4"
            r = render(e, root / "cache", out, cfg=cfg, profile=RenderProfile(smart=True, gop=cfg.gop))
            self.assertEqual(r.smart_note, "")
            self.assertGreater(r.copied_frames, 100)
            self.assertEqual(frame_ids(out), wanted(e))


if __name__ == "__main__":
    unittest.main()
