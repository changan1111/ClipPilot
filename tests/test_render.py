import os
import tempfile
import threading
import unittest
from array import array
from fractions import Fraction
from pathlib import Path

from newsedit_core import ConformError, EDL, RenderError, conform, render
from newsedit_core.config import RenderProfile
from newsedit_core.probe import probe
from newsedit_core.proc import Cancelled, run
from tests.golden import make_golden, make_numbered


def frame_values(path) -> list[float]:
    """Average brightness of every frame (same conversion for every file we compare)."""
    res = run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v:0",
               "-vf", "scale=8:8:flags=area,format=gray", "-f", "rawvideo", "-"], 120, text=False)
    d = res.stdout
    return [sum(d[i * 64:(i + 1) * 64]) / 64 for i in range(len(d) // 64)]


def tone_onsets(path) -> list[float]:
    res = run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0",
               "-ac", "1", "-ar", "8000", "-f", "s16le", "-"], 120, text=False)
    s = array("h")
    s.frombytes(res.stdout)
    onsets, last = [], -10**9
    for i, v in enumerate(s):
        if abs(v) > 8000:
            if i - last > 1600:          # more than 0.2 s since the previous loud sample
                onsets.append(i / 8000)
            last = i
    return onsets


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(cls._tmp.name)
        cls.root = root
        make_numbered(root / "numbered.mp4")
        clips = make_golden(root / "clips")
        cls.cache = root / "cache"
        cls.num = conform(root / "numbered.mp4", cls.cache)
        cls.other = conform(clips["cfr25"], cls.cache)
        cls.master_values = frame_values(cls.num.conformed)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def edl(self, ranges):
        e = EDL("test programme", Fraction(25))
        e.add_source("A", self.num)
        e.add_ranges("A", ranges, total_frames=len(self.master_values))
        return e

    def source_index_of(self, value):
        return min(range(len(self.master_values)), key=lambda j: abs(self.master_values[j] - value))

    def check_exact_frames(self, out, ranges):
        expected = [f for a, b in ranges for f in range(a, b)]
        got = [self.source_index_of(v) for v in frame_values(out)]
        self.assertEqual(got, expected)

    def test_master_has_distinct_frames(self):
        self.assertEqual(len(self.master_values), 120)
        self.assertEqual(len({round(v) for v in self.master_values}), 120)

    def test_frame_exact_cuts_and_audio_positions(self):
        ranges = [(10, 35), (48, 60), (78, 118)]
        out = self.root / "out1.mp4"
        res = render(self.edl(ranges), self.cache, out, profile=RenderProfile(chunk_frames=20, workers=2, loudness_target=None))   # this test reads absolute tone levels
        self.assertEqual(res.planned_frames, 77)
        self.assertEqual(res.actual_frames, 77)
        self.assertGreater(res.chunks, 3)
        self.check_exact_frames(out, ranges)
        # tone onsets: source second 1 -> 0.60 s, second 2 -> 1.08 s, second 4 -> 2.36 s
        got = tone_onsets(out)
        self.assertEqual(len(got), 3, got)
        for g, want in zip(got, (0.60, 1.08, 2.36)):
            self.assertAlmostEqual(g, want, delta=0.015)

    def test_loudness_is_normalised_to_the_target_by_default(self):
        import re
        out = self.root / "loud1.mp4"
        res = render(self.edl([(0, 100)]), self.cache, out)
        self.assertRegex(res.report, r"Loudness\s+: .* LUFS -> -23 LUFS")
        r = run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(out), "-af", "ebur128=peak=true", "-vn", "-f", "null", "-"], 120)
        s = r.stderr[r.stderr.rfind("Summary:"):]
        self.assertAlmostEqual(float(re.search(r"I:\s+(-?[\d.]+) LUFS", s).group(1)), -23.0, delta=1.0)
        off = render(self.edl([(0, 100)]), self.cache, self.root / "loud0.mp4", profile=RenderProfile(loudness_target=None))
        self.assertNotIn("Loudness", off.report)

    def test_chunking_does_not_change_the_picture(self):
        ranges = [(5, 95)]
        a, b = self.root / "c_small.mp4", self.root / "c_big.mp4"
        render(self.edl(ranges), self.cache, a, profile=RenderProfile(chunk_frames=7, workers=3))
        render(self.edl(ranges), self.cache, b, profile=RenderProfile(chunk_frames=750, workers=1))
        self.check_exact_frames(a, ranges)
        self.check_exact_frames(b, ranges)

    def test_audio_and_video_lengths_match(self):
        out = self.root / "len.mp4"
        render(self.edl([(0, 50), (60, 120)]), self.cache, out)
        info = probe(out)
        self.assertAlmostEqual(info.audio.duration, 110 / 25, delta=0.04)
        self.assertEqual(info.audio.sample_rate, 48000)

    def test_two_sources_in_one_programme(self):
        e = self.edl([(0, 30)])
        e.add_source("B", self.other)
        e.add_ranges("B", [(0, 40)], total_frames=100)
        out = self.root / "two.mp4"
        res = render(e, self.cache, out)
        self.assertEqual(res.actual_frames, 70)

    def test_report_and_clean_directory(self):
        out = self.root / "rep" / "show.mp4"
        res = render(self.edl([(0, 25), (50, 75)]), self.cache, out)
        text = res.report_path.read_text()
        self.assertIn("Planned frames : 50", text)
        self.assertIn("Difference     : 0 frames", text)
        self.assertEqual(sorted(p.name for p in out.parent.iterdir()), ["show.mp4", "show.qc.txt"])

    def test_bad_plans_are_refused_before_any_work(self):
        e = self.edl([(0, 25)])
        e.segments[0] = type(e.segments[0])("A", 100, 200)
        out = self.root / "never.mp4"
        with self.assertRaises(RenderError):
            render(e, self.cache, out)
        self.assertFalse(out.exists())

    def test_missing_master_is_explained(self):
        e = self.edl([(0, 25)])
        e.sources["A"]["key"] = "does-not-exist"
        with self.assertRaises(RenderError) as cm:
            render(e, self.cache, self.root / "x.mp4")
        self.assertIn("conform", str(cm.exception))

    def test_cancel_before_start_leaves_nothing(self):
        ev = threading.Event()
        ev.set()
        out_dir = self.root / "cancelled"
        with self.assertRaises(RenderError):
            render(self.edl([(0, 100)]), self.cache, out_dir / "a.mp4",
                   profile=RenderProfile(chunk_frames=10, workers=2), cancel=ev)
        self.assertEqual(list(out_dir.iterdir()), [])

    def test_failed_render_does_not_replace_existing_file(self):
        out = self.root / "keep.mp4"
        render(self.edl([(0, 25)]), self.cache, out)
        before = out.read_bytes()
        e = self.edl([(0, 25)])
        e.sources["A"]["key"] = "does-not-exist"
        with self.assertRaises(RenderError):
            render(e, self.cache, out)
        self.assertEqual(out.read_bytes(), before)

    def test_progress_is_reported(self):
        seen = []
        render(self.edl([(0, 60)]), self.cache, self.root / "prog.mp4",
               profile=RenderProfile(chunk_frames=20), progress=lambda s, d, t: seen.append((s, d, t)))
        self.assertEqual([x for x in seen if x[0] == "video"][-1], ("video", 3, 3))
        self.assertEqual(seen[-1][0], "join")


class CancelProc(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "uses sleep")
    def test_cancel_stops_a_running_tool(self):
        import time
        ev = threading.Event()
        threading.Timer(0.3, ev.set).start()
        t = time.time()
        with self.assertRaises(Cancelled):
            run(["sleep", "10"], timeout=30, cancel=ev)
        self.assertLess(time.time() - t, 3)


if __name__ == "__main__":
    unittest.main()
