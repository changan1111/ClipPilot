"""V7.0: what makes ClipPilot run on Windows, tested on any system: the certificate without openssl, Windows paths, the default folders,
and the tools script behind the .bat files. (Starting the server on a real Windows computer is NOT covered here.)"""
import sys
import re
import ssl
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


class Certificate(unittest.TestCase):
    def test_a_certificate_is_made_without_the_openssl_program(self):
        from newsedit_core import tls
        with tempfile.TemporaryDirectory() as d, mock.patch.object(tls.shutil, "which", return_value=None):
            cert, key = tls.make_cert(d, extra_names=("newsroom.example", "10.1.2.3"))
            ctx = tls.server_context(cert, key)                           # the certificate and key load and belong together
            self.assertIsInstance(ctx, ssl.SSLContext)
            from cryptography import x509
            c = x509.load_pem_x509_certificate(Path(cert).read_bytes())
            san = c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            self.assertIn("localhost", san.get_values_for_type(x509.DNSName))
            self.assertIn("newsroom.example", san.get_values_for_type(x509.DNSName))
            ips = [str(i) for i in san.get_values_for_type(x509.IPAddress)]
            self.assertIn("127.0.0.1", ips)
            self.assertIn("10.1.2.3", ips)

    def test_a_second_call_keeps_the_certificate(self):
        from newsedit_core import tls
        with tempfile.TemporaryDirectory() as d, mock.patch.object(tls.shutil, "which", return_value=None):
            c1, _ = tls.make_cert(d)
            before = Path(c1).read_bytes()
            tls.make_cert(d)
            self.assertEqual(Path(c1).read_bytes(), before)


class Paths(unittest.TestCase):
    def test_share_urls_and_drive_roots(self):
        from newsedit_core.intake import norm_folder
        self.assertEqual(norm_folder("smb://nas/NEWS/clips/", windows=False), "/Volumes/NEWS/clips")
        self.assertEqual(norm_folder("smb://nas/NEWS/clips/", windows=True), "\\\\nas\\NEWS\\clips")
        self.assertEqual(norm_folder("D:\\Media\\", windows=True), "D:\\Media")
        self.assertEqual(norm_folder("D:\\", windows=True), "D:\\")
        self.assertEqual(norm_folder("/Users/me/Movies/", windows=False), "/Users/me/Movies")

    def test_default_folders_on_windows_avoid_the_desktop(self):
        from newsedit_core.init import default_settings
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            (home / "Videos").mkdir()
            win = default_settings(home / "app", True, home, windows=True)
            mac = default_settings(home / "app", True, home, windows=False)
        self.assertIn(str(home / "Videos"), win["media_roots"])
        self.assertTrue(win["dest"].endswith("PLAYOUT_INBOX") and "ClipPilot" in win["dest"])
        self.assertIn("Desktop", mac["dest"])

    def test_the_sound_check_names_a_clip_from_a_windows_path(self):
        from newsedit_core import detect
        got = detect.looks_multicam([r"C:\Media\a.mp4", r"C:\Media\b.mp4"], reader=lambda p, s=0.0: None)
        self.assertEqual(got["ratios"], {"b.mp4": None})

    def test_the_screens_read_windows_paths(self):
        for f in ("simple.js", "app.js"):
            js = (ROOT / "newsedit_core" / "ui" / f).read_text()
            self.assertIn("isPathLine", js)
            self.assertNotIn('startsWith("/")', js)


class Tools(unittest.TestCase):
    def setUp(self):
        import importlib
        sys.path.insert(0, str(ROOT / "Windows"))
        self.t = importlib.import_module("windows_tools") if (ROOT / "Windows" / "windows_tools.py").is_file() else None
        self.assertIsNotNone(self.t)

    def test_a_password_is_three_groups_of_four(self):
        self.assertRegex(self.t.genpw(), r"^[a-z2-9]{4}(-[a-z2-9]{4}){2}$")

    def test_children_run_in_utf8_mode(self):
        self.assertEqual(self.t.env()["PYTHONUTF8"], "1")

    def test_the_environment_python_is_found_where_the_system_puts_it(self):
        p = self.t.venv_python()
        self.assertEqual(p.parent.name, "Scripts" if self.t.IS_WIN else "bin")

    def test_every_bat_file_has_windows_line_endings_and_calls_the_tools(self):
        bats = sorted((ROOT / "Windows").glob("*.bat"))
        self.assertGreaterEqual(len(bats), 5)
        for b in bats:
            raw = b.read_bytes()
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), b.name)
            if b.name != "STOP_CLIPPILOT.bat":
                self.assertIn(b"windows_tools.py", raw, b.name)

    def test_the_tools_file_does_not_use_mac_only_commands(self):
        src = (ROOT / "Windows" / "windows_tools.py").read_text()
        for bad in ("osascript", "brew ", "xattr", "chmod"):
            self.assertNotIn(bad, src.replace("brew install ffmpeg", ""))


if __name__ == "__main__":
    unittest.main()
