"""V6.5: the simple screen (/), the advanced screen (/advanced) and the exact calls the simple screen makes."""
import re
import time
import unittest
from pathlib import Path

from tests import test_web as tw

UI = Path(__file__).resolve().parent.parent / "newsedit_core" / "ui"


class Files(unittest.TestCase):
    def test_every_id_the_script_uses_exists_in_the_page(self):
        html, js = (UI / "simple.html").read_text(), (UI / "simple.js").read_text()
        ids = set(re.findall(r'\$\("([A-Za-z0-9_]+)"\)', js))
        have = set(re.findall(r'\bid="([A-Za-z0-9_]+)"', html))
        self.assertEqual(sorted(ids - have), [])

    def test_the_four_edit_types_are_buttons_and_the_screen_always_says_which_is_used(self):
        html, js = (UI / "simple.html").read_text(), (UI / "simple.js").read_text()
        self.assertEqual(re.findall(r'<button type="button" data-t="(\w+)"', html), ["auto", "interview", "block", "story_order"])
        self.assertIn("function showType(", js)
        self.assertIn("ClipPilot chose Auto Shots", js)
        self.assertIn("Let ClipPilot decide", js)

    def test_the_page_obeys_the_strict_security_policy(self):
        html = (UI / "simple.html").read_text()
        self.assertNotRegex(html, r"\son[a-z]+=")                      # no inline handlers
        self.assertNotIn("style=", html)                                 # no inline styles
        self.assertEqual(len(re.findall(r"<script", html)), 1)
        self.assertIn('src="/simple.js"', html)


class Served(tw.Env):
    def test_root_is_the_simple_screen_and_advanced_is_the_old_one(self):
        import http.client
        for path, want in (("/", "Approve and send"), ("/advanced", "autoForm")):
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            c.request("GET", path, headers={"Host": f"127.0.0.1:{self.port}"})
            r = c.getresponse()
            self.assertEqual(r.status, 200, path)
            self.assertIn(want, r.read().decode(), path)
            c.close()
        for path in ("/simple.js", "/simple.css", "/advanced", "/app.js"):
            self.assertEqual(self.c.req("GET", path)[0], 200, path)
        self.assertRegex(__import__("newsedit_core").__version__, r"^\d+\.\d+\.\d+$")


class SimpleFlow(tw.Env):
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

    def test_drop_plan_approve_for_auto_shots(self):
        a, b = self.clip("a.mp4", seconds=8), self.clip("b.mp4", seconds=8)
        rec = self.c.req("POST", "/api/recommend", {"mode": "auto", "preset": "package", "clips": [a, b]})[1]
        s = rec["settings"]
        body = {"mode": "auto", "clips": [a, b], "name": "a", "dur": str(rec["dur"]), "buffer": False, "quality": s["quality"],
                "variety": s["variety"], "protect": "", "strategy": s["strategy"], "story_text": "", "clip_notes": ""}
        st, js, _ = self.c.req("POST", "/api/auto", {**body, "output": "plan"})
        self.assertEqual(st, 201, js)
        plan = self.wait(js["id"])
        self.assertEqual(plan["state"], "done", plan.get("error"))
        st, js, _ = self.c.req("POST", "/api/auto", {**body, "output": "timeline", "ref_layer": True, "seed": plan["plan"]["seed"]})
        self.assertEqual(st, 201, js)
        done = self.wait(js["id"])
        self.assertEqual(done["state"], "done", done.get("error"))
        self.assertTrue(done["timeline"].endswith(".fcpxml"))


if __name__ == "__main__":
    unittest.main()
