"""V6.3: shot-size variety (shotsize.py + the editorial layer)."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from newsedit_core import shotsize
from newsedit_core.autocut import CutConfig
from newsedit_core.editorial import EditorialConfig, plan_auto_shots_scored, size_run
from tests.scenarios import Footage, shot, sig

CFG = CutConfig()


def footage(sizes_by_clip, n=6, dur=6):
    return Footage({c: [shot(dur, sig(f"{c}{i}")) for i in range(n)] for c in sizes_by_clip})


def plan(sizes_by_clip, secs=36, ec=None, n=6):
    f = footage(sizes_by_clip, n)

    def size_probe(material, s, e):
        sz = sizes_by_clip[material.source]
        return (sz, {"close": 0.5, "medium": 0.2, "wide": 0.08}.get(sz))
    return plan_auto_shots_scored(f.materials(), secs, CFG, "use", {}, f.probe, f.motion, ec=ec, size_probe=size_probe)


def sizes_in_order(p, sizes_by_clip):
    return [sizes_by_clip[d["source"]] for d in p.decisions if d["decision"] == "selected"]


def longest_run(seq):
    best = run = 1
    for a, b in zip(seq, seq[1:]):
        run = run + 1 if a == b else 1
        best = max(best, run)
    return best


class Classify(unittest.TestCase):
    def test_classes(self):
        self.assertEqual([shotsize.classify(x) for x in (None, 0.05, 0.119, 0.12, 0.29, 0.30, 0.8)],
                         [None, "wide", "wide", "medium", "medium", "close", "close"])

    def test_tallest_face_is_used_and_no_face_is_not_a_size(self):
        g = np.zeros((360, 640), np.uint8)
        self.assertEqual(shotsize.tallest_face_ratio(g, lambda img: [36, 90, 54]), 0.25)
        self.assertIsNone(shotsize.tallest_face_ratio(g, lambda img: []))

    def test_size_run_counts_only_known_equal_neighbours(self):
        self.assertEqual(size_run(["close", "close"], "close"), 2)
        self.assertEqual(size_run(["close", None, "close"], "close"), 1)
        self.assertEqual(size_run(["close"] * 5, "close"), 3)
        self.assertEqual(size_run(["close"], None), 0)


class Variety(unittest.TestCase):
    def test_variety_breaks_up_runs_of_the_same_size(self):
        sizes = {"a": "close", "b": "medium", "c": "wide"}
        off = plan(sizes, ec=EditorialConfig(use_size=False))
        on = plan(sizes, ec=EditorialConfig(use_size=True))
        self.assertEqual(on.stats["case"], "PLENTY")
        self.assertGreaterEqual(longest_run(sizes_in_order(off, sizes)), 3)
        self.assertLessEqual(longest_run(sizes_in_order(on, sizes)), 2)
        self.assertEqual(on.stats["size_measured"], 18)

    def test_same_footage_same_cut(self):
        sizes = {"a": "close", "b": "medium", "c": "wide"}
        p1, p2 = plan(sizes), plan(sizes)
        self.assertEqual([(s.source, s.in_frame, s.out_frame) for s in p1.segments], [(s.source, s.in_frame, s.out_frame) for s in p2.segments])

    def test_unknown_sizes_change_nothing(self):
        none = {"a": None, "b": None, "c": None}
        a = plan(none, ec=EditorialConfig(use_size=True))
        b = plan(none, ec=EditorialConfig(use_size=False))
        self.assertEqual([(s.source, s.in_frame, s.out_frame) for s in a.segments], [(s.source, s.in_frame, s.out_frame) for s in b.segments])
        self.assertEqual(a.stats["size_measured"], 0)
        self.assertNotIn("shot_size_penalty", [k for d in a.decisions if d["decision"] == "selected" for k in d["scores"]])

    def test_the_reason_names_a_size_change_and_the_measurement_is_shown(self):
        sizes = {"a": "close", "b": "medium", "c": "wide"}
        p = plan(sizes)
        sel = [d for d in p.decisions if d["decision"] == "selected"]
        text = " ".join(r for d in sel for r in d["reasons"])
        self.assertIn("changes the shot size", text)
        self.assertTrue(all("shot_size" in d["measurements"] for d in sel))
        self.assertTrue(all("shot_size_penalty" in d["scores"] for d in sel))

    def test_the_probe_failing_is_not_an_error(self):
        f = footage({"a": 0})

        def boom(material, s, e):
            raise RuntimeError("nope")
        p = plan_auto_shots_scored(f.materials(), 20, CFG, "use", {}, f.probe, f.motion, size_probe=boom)
        self.assertEqual(p.stats["size_measured"], 0)
        self.assertTrue(p.segments)


@unittest.skipUnless(shotsize.available(), "scikit-image not installed")
class RealFrames(unittest.TestCase):
    """A real photo of a face through ffmpeg and the real detector."""

    @classmethod
    def setUpClass(cls):
        import subprocess
        from PIL import Image
        from skimage import data, transform
        cls._t = tempfile.TemporaryDirectory()
        root = Path(cls._t.name)
        a = data.astronaut()
        close = (transform.resize(a[40:230, 110:300], (512, 512)) * 255).astype(np.uint8)
        imgs = {"medium": a, "close": close, "noface": np.full((360, 640, 3), 120, np.uint8)}
        cls.mats = {}
        for name, img in imgs.items():
            png, mp4 = root / f"{name}.png", root / f"{name}.mp4"
            Image.fromarray(img).save(png)
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", str(png), "-t", "3", "-r", "25", "-vf",
                            "scale=640:360:force_original_aspect_ratio=decrease,pad=640:360:(ow-iw)/2:(oh-ih)/2", "-pix_fmt", "yuv420p", str(mp4)], check=True)
            d = root / f"cache_{name}"
            d.mkdir()
            cls.mats[name] = SimpleNamespace(proxy=mp4, directory=d)

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def test_close_medium_and_no_face(self):
        self.assertEqual(shotsize.probe_size(self.mats["close"], 0, 3)[0], "close")
        self.assertEqual(shotsize.probe_size(self.mats["medium"], 0, 3)[0], "medium")
        self.assertEqual(shotsize.probe_size(self.mats["noface"], 0, 3), (None, None))

    def test_the_answer_is_cached_next_to_the_clip(self):
        m = self.mats["medium"]
        shotsize.probe_size(m, 0, 3)
        self.assertTrue((Path(m.directory) / "shotsize.json").is_file())
        self.assertEqual(shotsize.probe_size(m, 0, 3)[0], "medium")

    def test_no_proxy_means_not_measured(self):
        self.assertEqual(shotsize.probe_size(SimpleNamespace(proxy=None, directory=None), 0, 3), (None, None))


if __name__ == "__main__":
    unittest.main()
