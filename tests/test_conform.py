import json
import os
import tempfile
import unittest
import wave
from array import array
from pathlib import Path

from newsedit_core import (ConformError, ProbeError, ToolError, conform, fingerprint, probe)
from newsedit_core.proc import run
from newsedit_core.probe import video_timestamps
from tests.golden import ONSET, make_golden

FRAME = 0.04


def beep_onset(wav_path) -> float:
    with wave.open(str(wav_path), "rb") as w:
        rate = w.getframerate()
        samples = array("h")
        samples.frombytes(w.readframes(w.getnframes()))
    for i, s in enumerate(samples):
        if abs(s) > 8000:
            return i / rate
    raise AssertionError("no tone found")


def flash_onset(path) -> float:
    """Time of the first white frame, from the frame index and stream start."""
    res = run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v:0",
               "-vf", "scale=2:2,format=gray", "-f", "rawvideo", "-"], 120, text=False)
    data = res.stdout
    for i in range(len(data) // 4):
        if sum(data[i * 4:i * 4 + 4]) / 4 > 128:
            return probe(path).video.start_time + i * FRAME
    raise AssertionError("no flash found")


class ConformTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(cls._tmp.name)
        cls.clips = make_golden(root / "clips")
        cls.cache = root / "cache"
        cls.results = {}
        for name in ("cfr25", "vfr_phone", "ntsc2997", "video_only"):
            cls.results[name] = conform(cls.clips[name], cls.cache)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_probe_detects_vfr(self):
        self.assertFalse(probe(self.clips["cfr25"]).is_vfr)
        self.assertTrue(probe(self.clips["vfr_phone"]).is_vfr)

    def test_output_is_exact_constant_25fps(self):
        for name, r in self.results.items():
            with self.subTest(name):
                out = probe(r.conformed)
                self.assertEqual(str(out.video.r_frame_rate), "25")
                ts = video_timestamps(r.conformed)
                deltas = [b - a for a, b in zip(ts, ts[1:])]
                self.assertLess(max(abs(d - FRAME) for d in deltas), 1e-4)
                self.assertEqual(out.audio.sample_rate, 48000)
                self.assertEqual(out.audio.channels, 2)

    def test_duration_preserved(self):
        for name, r in self.results.items():
            with self.subTest(name):
                self.assertAlmostEqual(r.manifest["output_duration"], 4.0, delta=3 * FRAME)

    def test_audio_video_stay_locked(self):
        for name in ("cfr25", "vfr_phone", "ntsc2997"):
            r = self.results[name]
            with self.subTest(name):
                beep, flash = beep_onset(r.sync_audio), flash_onset(r.conformed)
                self.assertAlmostEqual(beep, ONSET, delta=0.03)
                self.assertAlmostEqual(flash, ONSET, delta=FRAME * 1.1)
                self.assertLessEqual(abs(beep - flash), FRAME * 1.1)

    def test_video_only_gets_silent_audio(self):
        r = self.results["video_only"]
        self.assertIsNotNone(probe(r.conformed).audio)
        self.assertTrue(r.manifest["warnings"])

    def test_cache_hit_and_key(self):
        again = conform(self.clips["cfr25"], self.cache)
        self.assertTrue(again.cache_hit)
        self.assertEqual(again.directory, self.results["cfr25"].directory)

    def test_cache_survives_rename(self):
        moved = Path(self._tmp.name) / "renamed_copy.mp4"
        moved.write_bytes(self.clips["cfr25"].read_bytes())
        self.assertEqual(fingerprint(moved), fingerprint(self.clips["cfr25"]))
        self.assertTrue(conform(moved, self.cache).cache_hit)

    def test_damaged_cache_entry_is_rebuilt(self):
        r = conform(self.clips["cfr25"], self.cache)
        r.proxy.write_bytes(b"")
        rebuilt = conform(self.clips["cfr25"], self.cache)
        self.assertFalse(rebuilt.cache_hit)
        self.assertGreater(rebuilt.proxy.stat().st_size, 0)

    def test_bad_files_are_rejected_cleanly(self):
        for name in ("garbage", "truncated"):
            with self.subTest(name):
                with self.assertRaises((ProbeError, ConformError)):
                    conform(self.clips[name], self.cache)
        with self.assertRaises(ProbeError):
            probe(Path(self._tmp.name) / "missing.mp4")

    def test_no_temp_leftovers(self):
        leftovers = [p.name for p in self.cache.iterdir() if p.name.startswith(".tmp-")]
        self.assertEqual(leftovers, [])

    def test_manifest_is_complete_json(self):
        m = json.loads((self.results["vfr_phone"].directory / "manifest.json").read_text())
        self.assertTrue(m["complete"])
        self.assertTrue(m["source_was_vfr"])


class ProcTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "uses sleep")
    def test_timeout_kills_process(self):
        import time
        t = time.time()
        with self.assertRaises(ToolError):
            run(["sleep", "10"], timeout=0.5)
        self.assertLess(time.time() - t, 3)


if __name__ == "__main__":
    unittest.main()
