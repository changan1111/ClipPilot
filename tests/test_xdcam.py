import json
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from newsedit_core import (DeliveryProfile, VerifyProfile, VerificationFailed, XDCAMError, XDCAMProfile, check_spec, deliver,
                           to_xdcam, verify)
from newsedit_core.__main__ import main
from newsedit_core.xdcam import encode_command
from tests.golden import make_programme

LOOSE = VerifyProfile(loudness_severity="warn")
FAST = DeliveryProfile(retries=1, retry_delay=0.0, free_space_margin=0)
X = XDCAMProfile()


def probe_json(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
                       capture_output=True, text=True)
    return json.loads(r.stdout)


def track_level(path, index):
    """Mean volume in dB of audio stream `index` (None = the file's first audio stream, mixed down)."""
    sel = "0:a:0" if index is None else f"0:a:{index}"
    r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(path), "-map", sel, "-af", "volumedetect",
                        "-f", "null", "-"], capture_output=True, text=True)
    import re
    m = re.search(r"mean_volume:\s*(-?[0-9.]+|-inf)", r.stderr)
    return -200.0 if m is None or m.group(1) == "-inf" else float(m.group(1))


class XDCAMTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        make_programme(cls.root / "show.mp4", seconds=6)
        make_programme(cls.root / "short.mp4", seconds=2)
        to_xdcam(cls.root / "show.mp4", cls.root / "show.mxf")
        # 2 s programme: 1 kHz on the left only, right silent
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=2",
                        "-f", "lavfi", "-i", "aevalsrc=exprs='0.2*sin(2*PI*1000*t)|0':sample_rate=48000:duration=2",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "25", "-c:a", "aac", "-b:a", "192k",
                        str(cls.root / "left_only.mp4")], check=True)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_output_matches_the_house_spec(self):
        d = probe_json(self.root / "show.mxf")
        v = next(s for s in d["streams"] if s["codec_type"] == "video")
        aud = [s for s in d["streams"] if s["codec_type"] == "audio"]
        self.assertEqual((v["codec_name"], v["width"], v["height"], v["pix_fmt"]),
                         ("mpeg2video", 1920, 1080, "yuv422p"))
        self.assertEqual(v["field_order"], "tt")
        self.assertEqual(v["r_frame_rate"], "25/1")
        self.assertAlmostEqual(int(v["bit_rate"]) / 50e6, 1.0, delta=0.05)
        self.assertEqual(v["profile"], "4:2:2")
        self.assertEqual(len(aud), 8)                                   # eight mono tracks, as in the playout's files
        for a in aud:
            self.assertEqual((a["codec_name"], int(a["sample_rate"]), a["channels"], a["bits_per_sample"]),
                             ("pcm_s24le", 48000, 1, 24))
        self.assertIn("mxf", d["format"]["format_name"])

    def test_frame_count_is_unchanged(self):
        r = to_xdcam(self.root / "short.mp4", self.root / "short.mxf")
        self.assertEqual(r.frames, 50)
        res = verify(self.root / "short.mxf", 50, xdcam=X)
        self.assertTrue(res.passed, res.report())

    def test_a_good_file_passes_every_check(self):
        res = verify(self.root / "show.mxf", 150, xdcam=X)
        self.assertTrue(res.passed, res.report())
        names = [c.name for c in res.checks]
        for n in ("xdcam video", "xdcam rate", "xdcam audio", "decode", "loudness"):
            self.assertIn(n, names)

    def test_a_plain_mp4_fails_the_spec_but_passes_without_it(self):
        self.assertTrue(verify(self.root / "show.mp4", 150).passed)
        res = verify(self.root / "show.mp4", 150, xdcam=X)
        self.assertFalse(res.passed)
        self.assertTrue(any(c.name == "xdcam video" and c.status == "fail" for c in res.checks))

    def test_wrong_bit_rate_fields_and_audio_are_each_caught(self):
        res = check_spec(self.root / "show.mxf", replace(X, bitrate="30M"))
        self.assertTrue(any(c.name == "xdcam rate" and c.status == "fail" for c in res))
        res = check_spec(self.root / "show.mxf", replace(X, field_order="bff"))
        self.assertTrue(any(c.name == "xdcam video" and "field order" in c.detail for c in res))
        res = check_spec(self.root / "show.mxf", replace(X, audio_tracks=4))
        self.assertTrue(any(c.name == "xdcam audio" and c.status == "fail" for c in res))

    def test_pcr_puts_left_and_right_unmixed_on_tracks_1_and_2(self):
        out = self.root / "lr.mxf"
        to_xdcam(self.root / "left_only.mp4", out)                      # default mode is pcr
        lv = [track_level(out, i) for i in range(8)]
        self.assertGreater(lv[0], -40)                                  # left tone on track 1
        for i in range(1, 8):
            self.assertLess(lv[i], -80, f"track {i + 1} should be silent")      # right is silent, the rest are empty
        self.assertTrue(verify(out, 50, rules=LOOSE, xdcam=X).passed)

    def test_mcr_gives_one_mixed_mono_track(self):
        out = self.root / "mono.mxf"
        mcr = replace(X, audio_mode="mcr")
        to_xdcam(self.root / "left_only.mp4", out, mcr)
        lv = [track_level(out, i) for i in range(8)]
        to_xdcam(self.root / "left_only.mp4", self.root / "lr2.mxf")
        left = track_level(self.root / "lr2.mxf", 0)                    # the left channel alone
        self.assertAlmostEqual(lv[0], left - 6.0, delta=1.0)           # (L + R) / 2 with R silent = -6 dB
        for i in range(1, 8):
            self.assertLess(lv[i], -80)
        res = verify(out, 50, rules=LOOSE, xdcam=mcr)
        self.assertTrue(res.passed, res.report())

    def test_loudness_is_measured_the_way_it_is_heard(self):
        # a pcr file is measured as left+right, an mcr file as the mono track on both sides
        pcr = verify(self.root / "show.mxf", 150, xdcam=X)
        lufs = next(c for c in pcr.checks if c.name == "loudness")
        self.assertEqual(lufs.status, "pass", lufs.detail)               # -23 LUFS programme stays -23 through the split

    def test_bad_audio_mode_and_track_count_are_refused(self):
        with self.assertRaises(XDCAMError):
            to_xdcam(self.root / "short.mp4", self.root / "x.mxf", replace(X, audio_mode="both"))
        with self.assertRaises(XDCAMError):
            to_xdcam(self.root / "short.mp4", self.root / "x.mxf", replace(X, audio_tracks=1))
        self.assertFalse((self.root / "x.mxf").exists())

    def test_unreadable_file_is_a_failed_check_not_an_exception(self):
        bad = self.root / "junk.mxf"
        bad.write_bytes(b"not a video" * 100)
        res = check_spec(bad, X)
        self.assertTrue(any(c.status == "fail" for c in res))

    def test_deliver_with_spec_puts_only_good_files_in_playout(self):
        dest = Path(tempfile.mkdtemp(dir=self.root))
        r = deliver(self.root / "show.mxf", dest, delivery=FAST, expected_frames=150, xdcam=X)
        self.assertEqual(r.state, "delivered")
        self.assertEqual(sorted(p.name for p in dest.iterdir()), ["show.mxf", "show.qc.txt"])
        self.assertIn("xdcam video", (dest / "show.qc.txt").read_text())
        dest2 = Path(tempfile.mkdtemp(dir=self.root))
        with self.assertRaises(VerificationFailed):
            deliver(self.root / "show.mp4", dest2, delivery=FAST, xdcam=X)
        self.assertEqual(list(dest2.iterdir()), [])

    def test_encode_refuses_bad_inputs_and_leaves_nothing_behind(self):
        out = self.root / "o"
        out.mkdir()
        with self.assertRaises(XDCAMError):
            to_xdcam(self.root / "show.mp4", out / "wrong.mp4")           # name must end in .mxf
        with self.assertRaises(XDCAMError):
            to_xdcam(self.root / "missing.mp4", out / "x.mxf")
        self.assertEqual(list(out.iterdir()), [])

    def test_existing_output_survives_a_failed_encode(self):
        out = self.root / "keep"
        out.mkdir()
        (out / "x.mxf").write_bytes(b"previous good file")
        with self.assertRaises(XDCAMError):
            to_xdcam(self.root / "missing.mp4", out / "x.mxf")
        self.assertEqual((out / "x.mxf").read_bytes(), b"previous good file")
        self.assertEqual([p.name for p in out.iterdir()], ["x.mxf"])

    def test_command_carries_the_v3_settings(self):
        c = encode_command(Path("a.mp4"), Path("b.mxf"), X)
        joined = " ".join(c)
        for frag in ("mpeg2video", "yuv422p", "-b:v 50M", "-minrate 50M", "-maxrate 50M", "-bufsize 36M",
                     "+ildct+ilme", "-g 12", "-bf 2", "pcm_s24le", "-ar 48000", "-filter_complex", "asplit=8", "-map [a7]", "setfield=tff",
                     "scale=1920:1080"):
            self.assertIn(frag, joined)

    def test_cli_encode_then_verify(self):
        out = self.root / "cli.mxf"
        self.assertEqual(main(["xdcam", str(self.root / "show.mp4"), str(out)]), 0)
        self.assertEqual(main(["verify", str(out), "--xdcam"]), 0)
        self.assertEqual(main(["verify", str(self.root / "show.mp4"), "--xdcam"]), 1)


if __name__ == "__main__":
    unittest.main()
