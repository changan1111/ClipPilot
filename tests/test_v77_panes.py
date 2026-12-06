"""V7.7: the Automatic cut form on /advanced has two panes (options list, setting with its meaning) built from the form's own inputs."""
import re
import unittest
from pathlib import Path

UI = Path(__file__).resolve().parent.parent / "newsedit_core" / "ui"


class Panes(unittest.TestCase):
    def setUp(self):
        self.js = (UI / "panes.js").read_text()
        self.html = (UI / "index.html").read_text()

    def test_script_is_loaded_after_app_js_and_served(self):
        self.assertLess(self.html.index("/app.js"), self.html.index("/panes.js"))
        from newsedit_core import web
        self.assertIn("/panes.js", web.UI_FILES)

    def test_every_option_points_at_an_input_that_exists(self):
        ids = re.findall(r'\{ id: "(a[a-z]+)"', self.js)
        self.assertGreaterEqual(len(ids), 25)
        for i in ids:
            self.assertIn(f'id="{i}"', self.html, i)

    def test_every_option_has_help_a_definition_and_a_recommended_value(self):
        for block in re.findall(r"\{ id: \"a[a-z]+\".*?rec: function", self.js, re.S):
            self.assertIn("title:", block)
            self.assertIn("help:", block)
            self.assertIn("def:", block)

    def test_no_inline_style_or_handlers_for_the_security_policy(self):
        self.assertNotIn(".innerHTML", self.js)
        self.assertNotRegex(self.js, r"setAttribute\(\s*[\"']style")

    def test_the_protect_error_names_the_bad_line(self):
        from newsedit_core.autocut import PlanError, keeps_from_items
        from newsedit_core.timebase import FrameRate
        with self.assertRaises(PlanError) as c:
            keeps_from_items(["hello"], {"/m/a.mp4": "a"}, FrameRate(25))
        self.assertIn("hello", str(c.exception))
        self.assertIn("Protect parts box", str(c.exception))


if __name__ == "__main__":
    unittest.main()
