"""V7.5: the timeline always carries BOTH layers (edited on top, the untouched original under every piece) and the settings screen shows them."""
import re
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from tests import test_web as tw

UI = Path(__file__).resolve().parent.parent / "newsedit_core" / "ui"


class Screen(unittest.TestCase):
    def setUp(self):
        self.html, self.js = (UI / "settings.html").read_text(), (UI / "settings.js").read_text()

    def test_the_three_buttons_and_both_layers_are_on_the_settings_screen(self):
        for i in ("bPlan", "bEdit", "bSend", "laneEdit", "laneOrig", "scrub"):
            self.assertIn(f'id="{i}"', self.html)
        for t in ("Preview plan", "Preview edited copy", "Send to timeline"):
            self.assertIn(t, self.html)
        self.assertIn("ref_layer", self.js)
        self.assertIn("ORIG_", self.js)                       # after sending, the real timeline file is opened and the ORIG_ clips are counted
        self.assertIn('id="ref_layer"', self.js.replace("'", '"').replace('{id:"ref_layer"', 'id="ref_layer"'))

    def test_every_id_the_script_uses_exists(self):
        ids = set(re.findall(r'\$\("([A-Za-z0-9_]+)"\)', self.js))
        have = set(re.findall(r'\bid="([A-Za-z0-9_]+)"', self.html))
        self.assertEqual(sorted(ids - have - {"in", "sw"}), [])   # "in" and "sw" are the setting control, drawn by the script

    def test_no_inline_style_or_script_for_the_security_policy(self):
        self.assertNotIn("style=", self.html)
        self.assertNotRegex(self.html, r"\son[a-z]+=")
        self.assertEqual(len(re.findall(r"<script", self.html)), 1)


class Timeline(tw.Env):
    runner = True

    def setUp(self):
        super().setUp()
        self.c.login("ed@news.test", "secret-pw")

    def wait(self, jid, timeout=240):
        end = time.time() + timeout
        while time.time() < end:
            j = self.c.req("GET", f"/api/jobs/{jid}")[1]
            if j["state"] in ("done", "failed", "cancelled"):
                return j
            time.sleep(0.3)
        self.fail("job did not finish")

    def make(self, **extra):
        a, b = self.clip("a.mp4", seconds=8), self.clip("b.mp4", seconds=8)
        body = {"mode": "block", "clips": [a, b], "name": "layers", "quality": "use", "output": "timeline", **extra}
        st, js, _ = self.c.req("POST", "/api/auto", body)
        self.assertEqual(st, 201, js)
        done = self.wait(js["id"])
        self.assertEqual(done["state"], "done", done.get("error"))
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", "/api/timelines/" + done["timeline"], headers={"Host": f"127.0.0.1:{self.port}", "Cookie": f"ne_session={self.c.cookie}"})
        r = c.getresponse()
        raw = r.read()
        c.close()
        self.assertEqual(r.status, 200)
        return ET.fromstring(raw)

    def pieces(self, root):
        return [c for c in root.find(".//spine") if c.tag == "asset-clip"]

    def test_timeline_has_edited_and_original_under_every_piece_even_if_the_caller_says_nothing(self):
        root = self.make()                                       # no ref_layer sent: the server keeps the original layer
        pieces = self.pieces(root)
        self.assertGreaterEqual(len(pieces), 2)
        for c in pieces:
            refs = [k for k in c if k.tag == "asset-clip" and k.get("name", "").startswith("ORIG_")]
            self.assertEqual(len(refs), 1, c.get("name"))
            self.assertEqual(refs[0].find("adjust-volume").get("amount"), "-96dB")
            self.assertEqual(refs[0].get("duration"), c.get("duration"))

    def test_only_an_explicit_false_removes_the_original_layer(self):
        root = self.make(ref_layer=False)
        for c in self.pieces(root):
            self.assertFalse([k for k in c if k.get("name", "").startswith("ORIG_")])


if __name__ == "__main__":
    unittest.main()
