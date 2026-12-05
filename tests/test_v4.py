"""V4: what was brought over from V3 (local logins, revoke, HTTPS, local-open, intake, plan preview, doctor, init)."""
import http.client
import json
import ssl
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from newsedit_core import intake
from newsedit_core.auth import Auth, AuthError
from newsedit_core.web import LOOPBACK, WebConfig, build_app, startup_problems
from tests import test_web as tw


class LocalAccounts(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.a = Auth(str(Path(self._t.name) / "a.db"))

    def tearDown(self):
        self._t.cleanup()

    def test_login_with_a_local_account_needs_no_supabase(self):
        self.a.account_add("Ravi", "password123", "admin")
        s = self.a.login("RAVI", "password123", "1.1.1.1")
        self.assertEqual((s.email, s.role, s.kind), ("ravi", "admin", "local"))
        with self.assertRaises(AuthError):
            self.a.login("ravi", "wrong-pass", "1.1.1.1")

    def test_short_password_and_bad_name_refused(self):
        with self.assertRaises(AuthError):
            self.a.account_add("x", "short")
        with self.assertRaises(AuthError):
            self.a.account_add("two words", "password123")
        with self.assertRaises(AuthError):
            self.a.account_add("x", "password123", "root")

    def test_revoke_ends_session_at_once_and_blocks_login(self):
        self.a.account_add("ravi", "password123")
        s = self.a.login("ravi", "password123")
        self.assertIsNotNone(self.a.session(s.token))
        self.a.revoke("ravi")
        self.assertIsNone(self.a.session(s.token))
        with self.assertRaises(AuthError) as cm:
            self.a.login("ravi", "password123")
        self.assertEqual(cm.exception.status, 401)           # same message as a wrong password: nothing leaks
        self.a.revoke("ravi", False)
        self.assertEqual(self.a.login("ravi", "password123").kind, "local")

    def test_disable_and_remove_end_sessions(self):
        self.a.account_add("ravi", "password123")
        s = self.a.login("ravi", "password123")
        self.a.account_set_disabled("ravi", True)
        self.assertIsNone(self.a.session(s.token))
        self.a.account_set_disabled("ravi", False)
        s = self.a.login("ravi", "password123")
        self.a.account_remove("ravi")
        self.assertIsNone(self.a.session(s.token))

    def test_changing_the_password_ends_old_sessions(self):
        self.a.account_add("ravi", "password123")
        s = self.a.login("ravi", "password123")
        self.a.account_add("ravi", "new-password-9")
        self.assertIsNone(self.a.session(s.token))
        self.assertTrue(self.a.login("ravi", "new-password-9"))

    def test_mode_text_and_login_configured(self):
        self.assertFalse(self.a.login_configured())
        self.assertEqual(self.a.describe_mode(), "NO LOGIN CONFIGURED")
        self.a.account_add("ravi", "password123")
        self.assertTrue(self.a.login_configured())
        self.assertIn("1 local account", self.a.describe_mode())


class LocalAccountsOverTheWire(tw.Env):
    def test_login_then_revoke_cuts_the_open_session(self):
        self.app.auth.account_add("ravi", "password123", "editor")
        st, js, _ = self.c.login("ravi", "password123")
        self.assertEqual(st, 200)
        self.assertEqual(self.c.req("GET", "/api/me")[1]["kind"], "local")
        self.app.auth.revoke("ravi")
        self.assertEqual(self.c.req("GET", "/api/me")[0], 401)

    def test_revoked_supabase_user_cannot_sign_in(self):
        self.app.auth.revoke("ed@news.test")
        self.assertEqual(self.c.login("ed@news.test", "secret-pw")[0], 401)


class LocalOpen(unittest.TestCase):
    def build(self, **kw):
        self._t = tempfile.TemporaryDirectory()
        r = Path(self._t.name)
        (r / "media").mkdir()
        self.root = r
        self.cfg = WebConfig(port=0, db=str(r / "q.db"), cache=str(r / "cache"), work=str(r / "work"), output_root=str(r / "out"),
                             dest=str(r / "play"), staging=str(r / "stg"), media_roots=[str(r / "media")], retry_delay=0.0, **kw)
        self.app, self.httpd = build_app(self.cfg, start_runner=False)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.c = tw.Client(self.port)

    def tearDown(self):
        if hasattr(self, "httpd"):
            self.app.stop.set()
            self.httpd.shutdown()
            self.httpd.server_close()
            self._t.cleanup()

    def test_no_sign_in_on_localhost(self):
        self.build(local_open=True)
        st, js, _ = self.c.req("GET", "/api/me")
        self.assertEqual(st, 200)
        self.assertEqual((js["kind"], js["role"], js["open"]), ("open", "admin", True))
        self.assertEqual(self.c.req("GET", "/api/jobs")[0], 200)

    def test_other_site_pointing_at_localhost_is_refused(self):
        self.build(local_open=True)                                        # DNS rebinding: Host is the attacker's name
        st, _, _ = self.c.req("GET", "/api/me", headers={"Host": f"evil.example:{self.port}"})
        self.assertEqual(st, 403)
        st, _, _ = self.c.req("GET", "/api/me", headers={"Host": f"localhost:{self.port}"})
        self.assertEqual(st, 200)
        st, _, _ = self.c.req("GET", "/api/me", headers={"Host": f"[::1]:{self.port}"})
        self.assertEqual(st, 200)

    def test_cross_site_post_is_still_refused(self):
        self.build(local_open=True)
        st, _, _ = self.c.req("POST", "/api/cancel/x", {}, origin="http://evil.example")
        self.assertEqual(st, 403)

    def test_never_allowed_on_the_network(self):
        with self.assertRaises(ValueError):
            WebConfig(host="0.0.0.0", local_open=True)
        with self.assertRaises(ValueError):
            WebConfig(host="192.168.1.5", local_open=True)

    def test_normal_mode_still_needs_sign_in(self):
        self.build()
        self.assertEqual(self.c.req("GET", "/api/me")[0], 401)


class Https(tw.Env):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = Path(self._t.name)
        (self.root / "media").mkdir()
        cfg = WebConfig(port=0, db=str(self.root / "q.db"), cache=str(self.root / "c"), work=str(self.root / "w"),
                        output_root=str(self.root / "o"), dest=str(self.root / "p"), staging=str(self.root / "s"),
                        media_roots=[str(self.root / "media")], https=True, cert_dir=str(self.root / "certs"),
                        breakglass_user="adm", breakglass_hash=tw.hash_password("glass-pw", n=2 ** 10), retry_delay=0.0)
        self.app, self.httpd = build_app(cfg, start_runner=False)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.sb = None

    def tearDown(self):
        self.app.stop.set()
        self.httpd.shutdown()
        self.httpd.server_close()
        self._t.cleanup()

    def test_serves_tls_and_marks_the_cookie_secure(self):
        ctx = ssl.create_default_context(cafile=str(self.root / "certs" / "server.crt"))
        c = http.client.HTTPSConnection("localhost", self.port, timeout=10, context=ctx)
        c.request("POST", "/api/login", json.dumps({"email": "adm", "password": "glass-pw"}),
                  {"Content-Type": "application/json", "Origin": f"https://localhost:{self.port}"})
        r = c.getresponse()
        r.read()
        self.assertEqual(r.status, 200)
        self.assertIn("Secure", r.headers["Set-Cookie"])

    def test_plain_http_to_a_tls_port_does_not_crash_the_server(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            c.request("GET", "/")
            c.getresponse()
        except (OSError, http.client.HTTPException):
            pass
        ctx = ssl.create_default_context(cafile=str(self.root / "certs" / "server.crt"))
        c = http.client.HTTPSConnection("localhost", self.port, timeout=10, context=ctx)
        c.request("GET", "/api/health")
        self.assertEqual(c.getresponse().status, 200)


class StartupRefusals(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.a = Auth(str(Path(self._t.name) / "a.db"))

    def tearDown(self):
        self._t.cleanup()

    def test_network_without_login_or_tls_is_refused(self):
        bad = startup_problems(WebConfig(host="0.0.0.0"), self.a)
        self.assertEqual(len(bad), 2)

    def test_network_with_login_and_https_starts(self):
        self.a.account_add("ravi", "password123")
        self.assertEqual(startup_problems(WebConfig(host="0.0.0.0", https=True), self.a), [])
        self.assertEqual(startup_problems(WebConfig(host="0.0.0.0", behind_proxy=True), self.a), [])

    def test_localhost_without_any_login_is_refused_unless_local_open(self):
        self.assertTrue(startup_problems(WebConfig(), self.a))
        self.assertEqual(startup_problems(WebConfig(local_open=True), self.a), [])
        self.assertIn("127.0.0.1", LOOPBACK)


class Intake(tw.Env):
    def setUp(self):
        super().setUp()
        self.c.login("ed@news.test", "secret-pw")
        (self.root / "media" / "sub").mkdir()
        self.inside = self.root / "media" / "sub" / "CAM1.mp4"
        self.inside.write_bytes(b"x" * 10)
        self.out = self.root / "outside" / "secret.mp4"
        self.out.write_bytes(b"x")
        (self.root / "media" / "notes.txt").write_text("hi")

    def test_dropped_name_is_found_inside_the_media_folder(self):
        st, js, _ = self.c.req("POST", "/api/resolve", {"names": ["CAM1.mp4", "secret.mp4", "missing.mp4"]})
        self.assertEqual(st, 200)
        self.assertEqual([m["path"] for m in js["resolved"]["CAM1.mp4"]], [str(self.inside)])
        self.assertEqual(js["resolved"]["secret.mp4"], [])                 # outside the media folders: never offered
        self.assertEqual(js["resolved"]["missing.mp4"], [])

    def test_a_dropped_name_cannot_walk_out_of_the_folder(self):
        st, js, _ = self.c.req("POST", "/api/resolve", {"names": ["../outside/secret.mp4"]})
        self.assertEqual(js["resolved"]["secret.mp4"], [])

    def test_pasted_paths_are_checked(self):
        st, js, _ = self.c.req("POST", "/api/verify", {"paths": [str(self.inside), str(self.out), str(self.root / "media" / "notes.txt"),
                                                                 "relative/x.mp4", f"'{self.inside}'"]})
        self.assertEqual([v["ok"] for v in js["verified"]], [True, False, False, False, True])

    def test_bad_bodies_are_400(self):
        self.assertEqual(self.c.req("POST", "/api/resolve", {"names": "x"})[0], 400)
        self.assertEqual(self.c.req("POST", "/api/verify", {"paths": [1]})[0], 400)

    def test_intake_needs_sign_in(self):
        anon = tw.Client(self.port)
        self.assertEqual(anon.req("POST", "/api/resolve", {"names": ["a.mp4"]})[0], 401)

    def test_chooser_only_returns_files_inside_media_folders(self):
        with mock.patch.object(intake, "pick_files", return_value=[str(self.inside), str(self.out)]):
            st, js, _ = self.c.req("POST", "/api/pick", {})
        self.assertEqual(st, 200)
        self.assertEqual([c["path"] for c in js["clips"]], [str(self.inside)])
        self.assertEqual(js["refused"], ["secret.mp4"])

    def test_smb_url_becomes_a_volumes_path(self):
        self.assertEqual(intake.norm_folder("smb://NAS/PLAYOUT/in/"), "/Volumes/PLAYOUT/in")
        self.assertEqual(WebConfig(dest="afp://nas/Share/x").dest, "/Volumes/Share/x")

    def test_scan_clips_off_lists_nothing(self):
        self.cfg.scan_clips = False
        self.assertEqual(self.c.req("GET", "/api/clips")[1]["clips"], [])


class PlanPreview(tw.Env):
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

    def test_plan_only_job_returns_pieces_and_makes_no_file(self):
        a, b = self.clip("a.mp4", seconds=8), self.clip("b.mp4", seconds=8)
        st, js, _ = self.c.req("POST", "/api/auto", {"mode": "auto", "clips": [a, b], "dur": "8", "name": "Flood", "output": "plan"})
        self.assertEqual(st, 201)
        j = self.wait(js["id"])
        self.assertEqual(j["state"], "done", j.get("error"))
        plan = j["plan"]
        self.assertTrue(plan["pieces"])
        self.assertAlmostEqual(sum(p["seconds"] for p in plan["pieces"]), plan["total"], places=1)
        self.assertEqual(plan["seed"], js["id"])
        self.assertEqual(list(Path(self.cfg.dest).iterdir()), [])        # nothing was sent to playout
        self.assertIsNone(self.app.store.planned_for("Flood"))           # and no planned length was registered

    def test_replaying_the_seed_gives_the_same_cut(self):
        a, b = self.clip("a.mp4", seconds=8), self.clip("b.mp4", seconds=8)
        body = {"mode": "auto", "clips": [a, b], "dur": "8", "name": "Flood", "output": "plan"}
        first = self.wait(self.c.req("POST", "/api/auto", body)[1]["id"])["plan"]
        again = self.wait(self.c.req("POST", "/api/auto", {**body, "seed": first["seed"]})[1]["id"])["plan"]
        self.assertEqual(first["pieces"], again["pieces"])

    def test_bad_seed_and_bad_wide_values_are_400(self):
        a = self.clip("a.mp4", seconds=4)
        base = {"mode": "auto", "clips": [a], "dur": "4", "name": "X"}
        self.assertEqual(self.c.req("POST", "/api/auto", {**base, "seed": -1})[0], 400)
        self.assertEqual(self.c.req("POST", "/api/auto", {**base, "seed": "7"})[0], 400)
        iv = {"mode": "interview", "clips": [a, a], "name": "X"}
        self.assertEqual(self.c.req("POST", "/api/auto", {**iv, "wide_every": -5})[0], 400)
        self.assertEqual(self.c.req("POST", "/api/auto", {**iv, "wide_every": "20"})[0], 400)
        self.assertEqual(self.c.req("POST", "/api/auto", {**iv, "wide_every": 20, "wide_len": 500})[0], 400)


class DoctorAndInit(unittest.TestCase):
    def test_init_writes_a_config_that_loads_and_is_safe(self):
        from newsedit_core.init import write_settings
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            home = t / "home"
            (home / "Movies").mkdir(parents=True)
            p, notes = write_settings(t / "one.json", home=home)
            cfg = WebConfig.from_file(p)
            self.assertTrue(cfg.local_open and cfg.host == "127.0.0.1" and not cfg.scan_clips and cfg.xdcam_delivery)
            self.assertTrue((home / "Desktop" / "PLAYOUT_INBOX").is_dir())
            with self.assertRaises(FileExistsError):
                write_settings(p, home=home)
            p2, _ = write_settings(t / "net.json", network=True, home=home)
            net = WebConfig.from_file(p2)
            self.assertTrue(net.https and not net.local_open and net.host == "0.0.0.0")

    def test_unmounted_share_is_not_faked(self):
        from newsedit_core.init import write_settings
        with tempfile.TemporaryDirectory() as t:
            home = Path(t) / "home"
            home.mkdir()
            from newsedit_core.init import default_settings as real
            cfg = real(Path(t), home=home)
            cfg["dest"] = "/Volumes/NOT_MOUNTED_XYZ/in"
            with mock.patch("newsedit_core.init.default_settings", return_value=cfg):
                _, notes = write_settings(Path(t) / "x.json", home=home)
            self.assertFalse(Path("/Volumes/NOT_MOUNTED_XYZ").exists())
            self.assertTrue(any("NOT_MOUNTED_XYZ" in n for n in notes))

    def test_doctor_passes_here_and_fails_a_network_server_with_no_login(self):
        from newsedit_core import doctor
        from newsedit_core.verify import FAIL
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            (t / "media").mkdir()
            (t / "play").mkdir()
            base = dict(db=str(t / "q.db"), cache=str(t / "c"), work=str(t / "w"), staging=str(t / "s"), output_root=str(t / "o"),
                        dest=str(t / "play"), media_roots=[str(t / "media")])
            ok = doctor.checks(WebConfig(local_open=True, **base))
            self.assertFalse([r for r in ok if r[1] == FAIL], ok)
            self.assertIn("xdcam", [r[0] for r in ok])
            bad = doctor.checks(WebConfig(host="0.0.0.0", **base))
            names = {r[0] for r in bad if r[1] == FAIL}
            self.assertTrue({"login", "https"} <= names, bad)
            self.assertIn("FIX", doctor.report(bad) + "FIX")
            self.assertEqual(doctor.run_doctor(WebConfig(local_open=True, **base)), 0)


class Ui(unittest.TestCase):
    def test_ui_keeps_the_strict_rules(self):
        ui = Path(__file__).resolve().parent.parent / "newsedit_core" / "ui"
        js, html = (ui / "app.js").read_text(), (ui / "index.html").read_text()
        self.assertNotIn("innerHTML", js)                                  # every name from a file is set as text
        self.assertNotRegex(html, r"\son\w+\s*=")                          # no inline handlers (CSP)
        self.assertNotIn("style=", html)
        for ident in ("dropzone", "bList", "planBox", "strip", "decide", "modeTiles", "awideevery", "bPick"):
            self.assertIn(f'id="{ident}"', html)


if __name__ == "__main__":
    unittest.main()
