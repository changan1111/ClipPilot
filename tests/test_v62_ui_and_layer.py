"""V6.2: recommended settings, the workflow tracker, and the original layer under every edited piece."""
import tempfile
import unittest
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

from newsedit_core.fcpxml import export_fcpxml
from newsedit_core.plan import EDL, Segment

UI = Path(__file__).resolve().parent.parent / "newsedit_core" / "ui"
MEDIA = {n: {"width": 1920, "height": 1080, "video_seconds": 20, "audio_seconds": 20, "audio_rate": 48000,
             "audio_channels": 2, "has_video": True, "has_audio": True, "path": f"/m/{n}.mp4"} for n in "AB"}


def _edl():
    e = EDL("x", Fraction(25))
    for n in "AB":
        e.sources[n] = {"key": n, "path": f"/m/{n}.mp4"}
    e.segments = [Segment("A", 25, 100), Segment("B", 0, 75), Segment("A", 200, 275)]
    return e


class OriginalLayer(unittest.TestCase):
    def export(self, **kw):
        with tempfile.TemporaryDirectory() as t:
            out = Path(t) / "t.fcpxml"
            export_fcpxml(_edl(), out, media=MEDIA, **kw)
            return ET.parse(out).getroot()

    def test_every_piece_has_its_original_at_the_same_moment(self):
        clips = self.export(ref_layer=True, number_pieces=True).findall(".//spine/asset-clip")
        self.assertEqual(len(clips), 3)
        for n, c in enumerate(clips, 1):
            refs = c.findall("asset-clip")
            self.assertEqual(len(refs), 1)
            r = refs[0]
            self.assertEqual(r.get("name"), f"ORIG_{n:02d}_{'B' if n == 2 else 'A'}")
            for a in ("ref", "start", "duration"):
                self.assertEqual(r.get(a), c.get(a), a)           # same source, same moment, same length
            self.assertEqual(r.get("offset"), c.get("start"))     # connected at the piece's own start
            self.assertEqual(r.get("lane"), "-1")
            self.assertEqual(r.find("adjust-volume").get("amount"), "-96dB")

    def test_off_by_default_so_plain_exports_are_unchanged(self):
        clips = self.export().findall(".//spine/asset-clip")
        self.assertTrue(all(c.find("asset-clip") is None for c in clips))


class Screen(unittest.TestCase):
    def setUp(self):
        self.html, self.js = (UI / "index.html").read_text(), (UI / "app.js").read_text()

    def test_one_press_recommended_settings_and_the_flow_tracker_exist(self):
        for needle in ('id="arecBtn"', 'id="flowList"', 'id="flowNext"', 'id="aoutput"', '<details id="adv"'):
            self.assertIn(needle, self.html)
        for needle in ("function applyRecommended", "function flowUpdate", "function flowJobs", "withOutput"):
            self.assertIn(needle, self.js)

    def test_the_tracker_has_nine_stages_in_order(self):
        labels = ["Clips chosen", "Cut type picked", "Recommended settings", "Length set", "Plan previewed",
                  "Pieces checked", "Added to queue", "Sent", "Finished"]
        pos = [self.js.index(f'label: "{l}') for l in labels]
        self.assertEqual(pos, sorted(pos))

    def test_the_options_are_inside_advanced(self):
        adv = self.html[self.html.index('<details id="adv"'):self.html.index("</details>", self.html.index('<details id="adv"'))]
        for i in ("aref", "abuf", "aqual", "astrat", "astory", "anotes", "aprot"):
            self.assertIn(f'id="{i}"', adv)


if __name__ == "__main__":
    unittest.main()
