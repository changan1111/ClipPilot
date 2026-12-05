"""V7.5: the product name is changed in one place (brand.json) with APPLY_BRAND.py."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class Brand(unittest.TestCase):
    def tree(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        shutil.copy(ROOT / "APPLY_BRAND.py", d / "APPLY_BRAND.py")
        (d / "brand.json").write_text(json.dumps({"name": "Acme", "applied": "ClipPilot"}))
        (d / "STOP_CLIPPILOT.bat").write_bytes(b"echo ClipPilot port\r\necho CLIPPILOT\r\n")
        (d / "ClipPilot_Settings_HTML").mkdir()
        (d / "newsedit_core" / "ui").mkdir(parents=True)
        (d / "newsedit_core" / "ui" / "logo.png").write_bytes(b"\x89PNG-new")
        (d / "newsedit_core" / "ui" / "settings.js").write_text("var n='ClipPilot';")
        (d / "ClipPilot_Settings_HTML" / "logo.png").write_bytes(b"old")
        (d / "V7_5_NOTES.md").write_text("ClipPilot history")
        (d / "newsedit.network.json").write_text('{"dest": "C:\\\\ClipPilot\\\\IN"}')
        (d / "x.py").write_text('p = "feedback/clippilot"  # ClipPilot')
        return d

    def run_it(self, d, *a):
        import importlib.util
        spec = importlib.util.spec_from_file_location("apply_brand_t", d / "APPLY_BRAND.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m.main(list(a), root=d)

    def test_one_name_changes_text_files_and_folder_names_and_keeps_line_endings(self):
        d = self.tree()
        self.assertEqual(self.run_it(d), 0)
        self.assertEqual((d / "STOP_ACME.bat").read_bytes(), b"echo Acme port\r\necho ACME\r\n")
        self.assertTrue((d / "Acme_Settings_HTML").is_dir())
        self.assertEqual((d / "x.py").read_text(), 'p = "feedback/acme"  # Acme')
        self.assertEqual((d / "Acme_Settings_HTML" / "logo.png").read_bytes(), b"\x89PNG-new")   # offline copy follows the logo
        self.assertEqual(json.loads((d / "brand.json").read_text())["applied"], "Acme")

    def test_history_and_your_own_settings_files_are_left_alone(self):
        d = self.tree()
        self.run_it(d)
        self.assertIn("ClipPilot", (d / "V7_5_NOTES.md").read_text())
        self.assertIn("ClipPilot", (d / "newsedit.network.json").read_text())

    def test_dry_run_writes_nothing_and_bad_names_are_refused(self):
        d = self.tree()
        self.assertEqual(self.run_it(d, "--dry-run"), 0)
        self.assertTrue((d / "STOP_CLIPPILOT.bat").exists())
        (d / "brand.json").write_text(json.dumps({"name": "two words", "applied": "ClipPilot"}))
        self.assertEqual(self.run_it(d), 2)

    def test_the_real_project_is_consistent(self):
        b = json.loads((ROOT / "brand.json").read_text())
        self.assertEqual(b["name"], b["applied"])
        self.assertIn(b["name"], (ROOT / "newsedit_core" / "ui" / "simple.html").read_text())


if __name__ == "__main__":
    unittest.main()
