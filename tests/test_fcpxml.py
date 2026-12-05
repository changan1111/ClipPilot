import tempfile
import unittest
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

from newsedit_core import EDL, FCPXMLError, MultiCam, Segment, export_fcpxml, export_multicam
from newsedit_core.__main__ import main
from newsedit_core.multicam import Source
from tests.golden import make_clip, make_programme


def secs(text: str) -> Fraction:
    """Read an FCPXML time like '3003/30000s' or '0s'."""
    assert text.endswith("s"), text
    return Fraction(text[:-1])


class FCPXMLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        for n in "AB":
            make_programme(cls.root / f"{n}.mp4", seconds=6)
        make_clip(cls.root / "ntsc.mp4", "30000/1001")
        # a sound-only file at 48 kHz
        from tests.golden import _ffmpeg
        _ffmpeg(["-f", "lavfi", "-i", "sine=f=440:r=48000:d=10", "-c:a", "pcm_s16le", str(cls.root / "R.wav")])

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def edl(self, segs, fps=Fraction(25), sources="AB") -> EDL:
        e = EDL("Evening news", fps)
        for sid in sources:
            e.sources[sid] = {"key": sid, "path": str(self.root / f"{sid}.mp4")}
        e.sources["R"] = {"key": "R", "path": str(self.root / "R.wav"), "kind": "audio"}
        e.segments = segs
        return e

    def export(self, e, name="x.fcpxml", **kw):
        out = self.root / name
        r = export_fcpxml(e, out, **kw)
        return r, ET.parse(out).getroot()

    # --- structure and exact times ---------------------------------------------
    def test_plain_edit_is_frame_exact(self):
        e = self.edl([Segment("A", 25, 100), Segment("B", 10, 60), Segment("A", 150, 160)])
        r, root = self.export(e)
        self.assertEqual(root.tag, "fcpxml")
        self.assertEqual(root.get("version"), "1.10")
        fmt = root.find("resources/format")
        self.assertEqual(fmt.get("frameDuration"), "1/25s")
        self.assertEqual((fmt.get("width"), fmt.get("height")), ("320", "180"))
        spine = root.find(".//spine")
        clips = list(spine)
        self.assertEqual(len(clips), 3)
        pos = 0
        for c, s in zip(clips, e.segments):
            self.assertEqual(secs(c.get("offset")), Fraction(pos, 25))
            self.assertEqual(secs(c.get("start")), Fraction(s.in_frame, 25))
            self.assertEqual(secs(c.get("duration")), Fraction(s.length, 25))
            pos += s.length
        self.assertEqual(secs(root.find(".//sequence").get("duration")), Fraction(e.total_frames, 25))
        self.assertEqual(r.audio_clips, 0)
        self.assertIsNone(root.find(".//spine//asset-clip/asset-clip"))        # nothing connected
        self.assertIsNone(root.find(".//audio-channel-source"))                # picture keeps its own sound

    def test_assets_point_at_the_original_files(self):
        e = self.edl([Segment("A", 0, 50), Segment("B", 0, 50)])
        _, root = self.export(e)
        assets = {a.get("name"): a for a in root.findall("resources/asset")}
        self.assertEqual(set(assets), {"A", "B"})
        for n in "AB":
            src = assets[n].find("media-rep").get("src")
            self.assertEqual(src, (self.root / f"{n}.mp4").resolve().as_uri())
            self.assertEqual(assets[n].get("hasVideo"), "1")
            self.assertEqual(assets[n].get("hasAudio"), "1")
            self.assertGreaterEqual(secs(assets[n].get("duration")), Fraction(50, 25))
        # every clip refers to an asset that exists
        ids = {a.get("id") for a in root.findall("resources/asset")}
        for c in root.findall(".//spine/asset-clip"):
            self.assertIn(c.get("ref"), ids)

    def test_ntsc_times_are_exact_and_timecode_is_drop_frame(self):
        fps = Fraction(30000, 1001)
        e = self.edl([Segment("A", 100, 250), Segment("A", 300, 330)], fps=fps, sources="A")
        _, root = self.export(e)
        self.assertEqual(root.find("resources/format").get("frameDuration"), "1001/30000s")
        c = root.findall(".//spine/asset-clip")
        self.assertEqual(c[0].get("start"), "100100/30000s")
        self.assertEqual(c[0].get("duration"), "150150/30000s")
        self.assertEqual(c[1].get("offset"), "150150/30000s")
        self.assertEqual(root.find(".//sequence").get("tcFormat"), "DF")
        for x in c:
            self.assertEqual(secs(x.get("start")) * fps, int(secs(x.get("start")) * fps))       # on the frame grid

    # --- sound from another source -----------------------------------------------
    def test_separate_sound_is_a_sample_exact_connected_clip(self):
        e = self.edl([Segment("A", 25, 100, 480, "R")])
        r, root = self.export(e)
        self.assertEqual(r.audio_clips, 1)
        pic = root.find(".//spine/asset-clip")
        off = pic.find("audio-channel-source")
        self.assertEqual(off.get("active"), "0")                                   # the picture's own sound is off
        snd = pic.find("asset-clip")
        self.assertEqual(snd.get("lane"), "-1")
        self.assertEqual(secs(snd.get("start")), Fraction(25 * 48000 // 25 + 480, 48000))     # frame 25 = 48000 samples
        self.assertEqual(secs(snd.get("offset")), Fraction(25, 25))                # attached at the picture's start time
        self.assertEqual(secs(snd.get("duration")), Fraction(75, 25))
        asset = next(a for a in root.findall("resources/asset") if a.get("id") == snd.get("ref"))
        self.assertIsNone(asset.get("hasVideo"))                                  # sound only
        self.assertEqual(asset.find("media-rep").get("src"), (self.root / "R.wav").resolve().as_uri())

    def test_continuous_sound_across_camera_cuts_is_one_clip(self):
        # picture cuts A | B | A; the recorder carries straight on (audio start of each = end of the one before)
        sr, fps = 48000, 25
        a_end = 50 * sr // fps + 0
        b_shift = a_end - 100 * sr // fps
        b_end = 150 * sr // fps + b_shift
        c_shift = b_end - 200 * sr // fps
        segs = [Segment("A", 0, 50, 0, "R"), Segment("B", 100, 150, b_shift, "R"), Segment("A", 200, 250, c_shift, "R")]
        e = self.edl(segs)
        # the originals are only 6 s: use supplied media facts for the longer picture
        media = {s: {"path": str(self.root / f"{s}.mp4"), "has_video": True, "has_audio": True, "width": 320, "height": 180,
                     "video_seconds": 12.0, "audio_seconds": 12.0, "audio_rate": 48000, "audio_channels": 2} for s in "AB"}
        media["R"] = {"path": str(self.root / "R.wav"), "has_video": False, "has_audio": True, "audio_seconds": 10.0,
                      "audio_rate": 48000, "audio_channels": 1}
        r, root = self.export(e, media=media)
        self.assertEqual(r.audio_clips, 1)
        snds = root.findall(".//spine/asset-clip/asset-clip")
        self.assertEqual(len(snds), 1)
        self.assertEqual(secs(snds[0].get("duration")), Fraction(150, 25))
        self.assertEqual(secs(snds[0].get("start")), 0)
        self.assertEqual(len(root.findall(".//audio-channel-source")), 3)

    def test_a_break_in_the_sound_makes_a_new_clip(self):
        e = self.edl([Segment("A", 0, 50, 0, "R"), Segment("B", 100, 150, 960, "R")])     # a jump of 20 ms
        media = {s: {"path": str(self.root / f"{s}.mp4"), "has_video": True, "has_audio": True, "width": 320, "height": 180,
                     "video_seconds": 12.0, "audio_seconds": 12.0} for s in "AB"}
        media["R"] = {"path": str(self.root / "R.wav"), "has_video": False, "has_audio": True, "audio_seconds": 10.0}
        r, root = self.export(e, media=media)
        self.assertEqual(r.audio_clips, 2)

    def test_picture_clip_with_its_own_sound_in_between_ends_the_run(self):
        e = self.edl([Segment("A", 0, 50, 0, "R"), Segment("B", 0, 25), Segment("A", 50, 100, 48000 * 3 - 0, "R")])
        r, root = self.export(e)
        self.assertEqual(r.audio_clips, 2)

    # --- multicam ------------------------------------------------------------------
    def test_multicam_timeline_exports_its_finished_cuts(self):
        mc = MultiCam("Interview", Fraction(25), reference="A", audio="R")
        mc.sources["A"] = Source("A", "A", str(self.root / "A.mp4"), "video", 0, True, 150, 288000)
        mc.sources["B"] = Source("B", "B", str(self.root / "B.mp4"), "video", 24000, True, 150, 288000)      # 0.5 s later
        mc.sources["R"] = Source("R", "R", str(self.root / "R.wav"), "audio", 9600, True, None, 480000)       # 0.2 s later
        from newsedit_core import Decision
        mc.decisions = [Decision(0, 50, "A", "auto"), Decision(50, 100, "B", "auto")]
        mc.min_shot_seconds = 0.2
        mc.override(70, 80, "A")
        r, root = self.export_mc(mc)
        starts = [secs(c.get("start")) for c in root.findall(".//spine/asset-clip")]
        names = [c.get("name") for c in root.findall(".//spine/asset-clip")]
        self.assertEqual(names, ["A", "B", "A", "B"])
        self.assertEqual(starts[1], Fraction(50 + 13, 25))                         # 0.5 s = 12.5 frames, rounds to 13
        self.assertEqual(r.audio_clips, 1)                                         # one recorder clip under all cuts
        snd = root.find(".//spine/asset-clip/asset-clip")
        self.assertEqual(secs(snd.get("start")), Fraction(9600, 48000))
        self.assertEqual(secs(snd.get("duration")), Fraction(100, 25))
        self.assertEqual(secs(root.find(".//sequence").get("duration")), Fraction(100, 25))

    def export_mc(self, mc):
        out = self.root / "mc.fcpxml"
        r = export_multicam(mc, out)
        return r, ET.parse(out).getroot()

    def test_unconfirmed_multicam_source_is_refused(self):
        mc = MultiCam("x", Fraction(25), reference="A", audio="R")
        mc.sources["A"] = Source("A", "A", str(self.root / "A.mp4"), "video", 0, True, 150, 288000)
        mc.sources["R"] = Source("R", "R", str(self.root / "R.wav"), "audio", 0, False, None, 480000)
        from newsedit_core import Decision
        mc.decisions = [Decision(0, 50, "A", "auto")]
        with self.assertRaises(Exception) as cm:
            export_multicam(mc, self.root / "no.fcpxml")
        self.assertIn("not confirmed", str(cm.exception))
        self.assertFalse((self.root / "no.fcpxml").exists())

    # --- refusals and files -----------------------------------------------------------
    def test_missing_original_is_a_plain_error_and_writes_nothing(self):
        e = self.edl([Segment("A", 0, 50)])
        e.sources["A"]["path"] = str(self.root / "gone.mp4")
        out = self.root / "gone.fcpxml"
        with self.assertRaises(FCPXMLError) as cm:
            export_fcpxml(e, out)
        self.assertIn("not there", str(cm.exception))
        self.assertFalse(out.exists())

    def test_sound_clip_used_for_picture_is_refused(self):
        e = self.edl([Segment("R", 0, 50)])
        with self.assertRaises(Exception):
            export_fcpxml(e, self.root / "bad.fcpxml")

    def test_sound_that_starts_before_its_clip_is_refused(self):
        e = self.edl([Segment("A", 0, 50, -100, "R")])
        with self.assertRaises(FCPXMLError):
            export_fcpxml(e, self.root / "neg.fcpxml")

    def test_names_with_markup_characters_stay_valid_xml(self):
        e = self.edl([Segment("A", 0, 50)])
        e.title = 'News <1> & "friends"'
        _, root = self.export(e, name="esc.fcpxml")
        self.assertEqual(root.find(".//project").get("name"), 'News <1> & "friends"')

    def test_existing_file_is_replaced_whole_and_no_temp_left(self):
        out = self.root / "keep.fcpxml"
        out.write_text("old")
        export_fcpxml(self.edl([Segment("A", 0, 50)]), out)
        self.assertTrue(out.read_text().startswith("<?xml"))
        self.assertEqual([p.name for p in self.root.glob("keep.fcpxml.tmp-*")], [])

    def test_cli(self):
        e = self.edl([Segment("A", 25, 100), Segment("B", 0, 25)])
        e.save(self.root / "edl.json")
        self.assertEqual(main(["fcpxml", str(self.root / "edl.json"), str(self.root / "cli.fcpxml"), "--event", "Day"]), 0)
        root = ET.parse(self.root / "cli.fcpxml").getroot()
        self.assertEqual(root.find(".//event").get("name"), "Day")
        self.assertEqual(root.find(".//project").get("name"), "Evening news")


if __name__ == "__main__":
    unittest.main()
