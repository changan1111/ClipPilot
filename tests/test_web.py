import http.client
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from newsedit_core.auth import hash_password, verify_password
from newsedit_core.web import WebConfig, build_app, inside
from tests.golden import make_programme


class FakeSupabase:
    def __init__(self):
        self.users = {"ed@news.test": ("secret-pw", "editor"), "boss@news.test": ("boss-pw", "admin")}
        self.mode = "up"
        me = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if me.mode == "down":
                    self.send_response(503)
                    self.end_headers()
                    return
                u = me.users.get(d["email"])
                if u and u[0] == d["password"]:
                    body = json.dumps({"user": {"email": d["email"], "app_metadata": {"role": u[1]}}}).encode()
                    self.send_response(200)
                else:
                    body = b'{"error":"invalid_grant"}'
                    self.send_response(400)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"


class Client:
    def __init__(self, port, headers=None):
        self.port, self.cookie, self.headers = port, None, headers or {}

    def req(self, method, path, body=None, headers=None, origin=True, ctype="application/json"):
        h = {"Host": f"127.0.0.1:{self.port}", **self.headers}
        if origin is True:
            h["Origin"] = f"http://127.0.0.1:{self.port}"
        elif origin:
            h["Origin"] = origin
        if self.cookie:
            h["Cookie"] = f"ne_session={self.cookie}"
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            h["Content-Type"] = ctype
        h.update(headers or {})
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, data, h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        try:
            js = json.loads(raw)
        except ValueError:
            js = None
        return r.status, js, r

    def login(self, email, pw, **kw):
        st, js, r = self.req("POST", "/api/login", {"email": email, "password": pw}, **kw)
        if st == 200:
            for line in r.headers.get_all("Set-Cookie") or []:
                if line.startswith("ne_session="):
                    self.cookie = line.split(";")[0].split("=", 1)[1] or None
        return st, js, r


class Env(unittest.TestCase):
    runner = False
    extra = {}

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = Path(self._t.name)
        for d in ("media", "play", "outside"):
            (self.root / d).mkdir()
        self.sb = FakeSupabase()
        self.cfg = WebConfig(port=0, db=str(self.root / "q.db"), cache=str(self.root / "cache"), work=str(self.root / "work"),
                             output_root=str(self.root / "out"), dest=str(self.root / "play"), staging=str(self.root / "stg"),
                             media_roots=[str(self.root / "media")], supabase_url=self.sb.url, supabase_anon_key="anon",
                             breakglass_user="local-admin", breakglass_hash=hash_password("glass-pw", n=2 ** 10),
                             retry_delay=0.0, **self.extra)
        self.app, self.httpd = build_app(self.cfg, start_runner=self.runner)
        if self.runner:
            self.app.runner.config.poll = 0.05
            self.app.runner.start()
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.c = Client(self.port)

    def tearDown(self):
        self.app.stop.set()
        self.httpd.shutdown()
        self.httpd.server_close()
        if self.runner:
            self.app.runner.stop()
        self.sb.httpd.shutdown()
        self.sb.httpd.server_close()
        self._t.cleanup()

    def clip(self, name="a.mp4", **kw):
        p = self.root / "media" / name
        make_programme(p, **kw)
        return str(p)

    def db(self):
        con = sqlite3.connect(self.cfg.db)
        con.row_factory = sqlite3.Row
        return con


class StaticAndHeaders(Env):
    def test_ui_served_with_strict_headers(self):
        st, _, r = self.c.req("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn("script-src 'self'", r.headers["Content-Security-Policy"])
        self.assertNotIn("unsafe-inline", r.headers["Content-Security-Policy"])
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(r.headers["X-Frame-Options"], "DENY")

    def test_no_inline_script_or_innerhtml_in_ui(self):
        ui = Path(__file__).parent.parent / "newsedit_core" / "ui"
        self.assertNotIn("innerHTML", (ui / "app.js").read_text())
        html = (ui / "index.html").read_text()
        self.assertNotIn("onclick", html)
        self.assertNotRegex(html, r"<script(?![^>]*src=)")

    def test_other_paths_are_not_served(self):
        for p in ("/../etc/passwd", "/newsedit_core/web.py", "/ui/app.js", "/%2e%2e/x"):
            self.assertEqual(self.c.req("GET", p)[0], 404, p)

    def test_logo_is_a_real_png_file_not_base64(self):
        ui = Path(__file__).parent.parent / "newsedit_core" / "ui"
        html = (ui / "index.html").read_text()
        self.assertIn('src="/logo.png"', html)
        self.assertNotIn("base64", html + (ui / "style.css").read_text())
        st, _, _ = self.c.req("GET", "/logo.png")
        self.assertEqual(st, 200)
        self.assertEqual((ui / "logo.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_health_needs_no_login(self):
        st, js, _ = self.c.req("GET", "/api/health")
        self.assertEqual((st, js), (200, {"ok": True}))


class Login(Env):
    def test_supabase_login_cookie_and_me(self):
        st, js, r = self.c.login("ed@news.test", "secret-pw")
        self.assertEqual((st, js["role"], js["kind"]), (200, "editor", "supabase"))
        cookie = r.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertNotIn("Secure", cookie)                 # plain HTTP, no trusted proxy
        self.assertEqual(self.c.req("GET", "/api/me")[1]["email"], "ed@news.test")

    def test_wrong_password_and_unauthenticated(self):
        st, js, _ = self.c.login("ed@news.test", "nope")
        self.assertEqual((st, js["error"]), (401, "wrong email or password"))
        self.assertEqual(self.c.req("GET", "/api/me")[0], 401)
        self.assertEqual(self.c.req("GET", "/api/jobs")[0], 401)

    def test_logout_ends_the_session(self):
        self.c.login("ed@news.test", "secret-pw")
        old = self.c.cookie
        self.assertEqual(self.c.req("POST", "/api/logout", {})[0], 200)
        self.c.cookie = old
        self.assertEqual(self.c.req("GET", "/api/me")[0], 401)

    def test_expired_session_is_refused(self):
        self.c.login("ed@news.test", "secret-pw")
        self.db().execute("update sessions set expires=1").connection.commit()
        self.assertEqual(self.c.req("GET", "/api/me")[0], 401)

    def test_offline_login_works_only_when_supabase_is_down(self):
        self.c.login("ed@news.test", "secret-pw")                      # fills the offline cache
        self.sb.mode = "down"
        st, js, _ = Client(self.port).login("ed@news.test", "secret-pw")
        self.assertEqual((st, js["kind"]), (200, "cached"))
        self.assertEqual(Client(self.port).login("ed@news.test", "wrong")[0], 401)
        self.assertEqual(Client(self.port).login("boss@news.test", "boss-pw")[0], 503)   # never signed in before

    def test_offline_login_expires(self):
        self.c.login("ed@news.test", "secret-pw")
        self.sb.mode = "down"
        con = self.db()
        con.execute("update users set expires_at=1")
        con.commit()
        self.assertEqual(Client(self.port).login("ed@news.test", "secret-pw")[0], 503)

    def test_rejection_by_supabase_deletes_the_offline_copy(self):
        self.c.login("ed@news.test", "secret-pw")
        self.sb.users["ed@news.test"] = ("changed-pw", "editor")        # password changed or user removed upstream
        self.assertEqual(Client(self.port).login("ed@news.test", "secret-pw")[0], 401)
        self.sb.mode = "down"
        self.assertEqual(Client(self.port).login("ed@news.test", "secret-pw")[0], 503)

    def test_break_glass_is_admin_and_loudly_audited(self):
        st, js, _ = self.c.login("local-admin", "glass-pw")
        self.assertEqual((st, js["role"], js["kind"]), (200, "admin", "breakglass"))
        audit = self.c.req("GET", "/api/audit")[1]["audit"]
        self.assertIn("BREAK-GLASS login", [a["action"] for a in audit])
        self.assertEqual(Client(self.port).login("local-admin", "wrong")[0], 401)

    def test_audit_is_admin_only(self):
        self.c.login("ed@news.test", "secret-pw")
        self.assertEqual(self.c.req("GET", "/api/audit")[0], 403)

    def test_repeated_failures_lock_out_even_the_right_password(self):
        for _ in range(10):
            self.assertEqual(Client(self.port).login("ed@news.test", "bad")[0], 401)
        self.assertEqual(Client(self.port).login("ed@news.test", "secret-pw")[0], 429)

    def test_password_hash_roundtrip(self):
        h = hash_password("pw", n=2 ** 10)
        self.assertTrue(verify_password("pw", h))
        self.assertFalse(verify_password("px", h))
        self.assertFalse(verify_password("pw", "garbage"))
        self.assertNotEqual(h, hash_password("pw", n=2 ** 10))          # salted


class CrossSite(Env):
    def test_changes_need_a_same_site_origin(self):
        body = {"email": "ed@news.test", "password": "secret-pw"}
        self.assertEqual(self.c.req("POST", "/api/login", body, origin="https://evil.example")[0], 403)
        self.assertEqual(self.c.req("POST", "/api/login", body, origin=False)[0], 403)
        self.assertEqual(self.c.req("POST", "/api/login", body, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.c.req("POST", "/api/login", body, origin=False, headers={"Sec-Fetch-Site": "same-origin"})[0], 200)
        self.assertEqual(self.c.req("POST", "/api/login", body)[0], 200)

    def test_json_only(self):
        self.assertEqual(self.c.req("POST", "/api/login", b"email=a&password=b", ctype="text/plain")[0], 415)


class CrossSiteAllowedOrigin(Env):
    extra = {"allowed_origins": ["https://edit.example.org"]}

    def test_configured_origin_is_accepted(self):
        body = {"email": "ed@news.test", "password": "secret-pw"}
        self.assertEqual(self.c.req("POST", "/api/login", body, origin="https://edit.example.org")[0], 200)


class TrustedProxy(Env):
    extra = {"trusted_proxies": ["127.0.0.1"]}

    def test_forwarded_headers_are_used_from_a_trusted_proxy(self):
        st, _, r = self.c.login("ed@news.test", "secret-pw", headers={"X-Forwarded-For": "203.0.113.9, 127.0.0.1",
                                                                      "X-Forwarded-Proto": "https"})
        self.assertEqual(st, 200)
        self.assertIn("Secure", r.headers["Set-Cookie"])
        self.assertIn("Strict-Transport-Security", r.headers)
        ips = [a["ip"] for a in self.app.auth.audit_log() if a["action"] == "login"]
        self.assertEqual(ips, ["203.0.113.9"])

    def test_client_cannot_hide_behind_a_fake_header_chain(self):
        # the proxy appends the real address last; anything the client put first is ignored
        self.c.login("ed@news.test", "secret-pw", headers={"X-Forwarded-For": "10.1.1.1, 198.51.100.7"})
        self.assertEqual([a["ip"] for a in self.app.auth.audit_log() if a["action"] == "login"], ["198.51.100.7"])


class UntrustedProxy(Env):
    def test_forwarded_headers_are_ignored_from_anyone_else(self):
        st, _, r = self.c.login("ed@news.test", "secret-pw", headers={"X-Forwarded-For": "203.0.113.9",
                                                                      "X-Forwarded-Proto": "https"})
        self.assertNotIn("Secure", r.headers["Set-Cookie"])
        self.assertEqual([a["ip"] for a in self.app.auth.audit_log() if a["action"] == "login"], ["127.0.0.1"])


class ClipPaths(Env):
    def setUp(self):
        super().setUp()
        self.c.login("ed@news.test", "secret-pw")
        self.secret = self.root / "outside" / "secret.mp4"
        make_programme(self.secret, seconds=2)

    def submit(self, clip, **kw):
        return self.c.req("POST", "/api/jobs", {"clip": clip, "keep": "0s-1s", **kw})

    def test_inside_helper(self):
        self.assertTrue(inside(self.root / "media" / "x.mp4", [self.root / "media"]))
        self.assertFalse(inside(self.root / "media" / ".." / "outside" / "secret.mp4", [self.root / "media"]))

    def test_clips_outside_the_media_folders_are_refused(self):
        self.assertEqual(self.submit(str(self.secret))[0], 400)
        self.assertEqual(self.submit(str(self.root / "media" / ".." / "outside" / "secret.mp4"))[0], 400)
        self.assertEqual(self.submit("/etc/passwd")[0], 400)
        self.assertEqual(self.submit("")[0], 400)

    @unittest.skipIf(os.name == "nt", "symlinks")
    def test_symlink_out_of_the_media_folder_is_refused_and_not_listed(self):
        link = self.root / "media" / "link.mp4"
        link.symlink_to(self.secret)
        self.assertEqual(self.submit(str(link))[0], 400)
        names = [c["name"] for c in self.c.req("GET", "/api/clips")[1]["clips"]]
        self.assertNotIn("link.mp4", names)

    def test_bad_requests(self):
        good = self.clip()
        self.assertEqual(self.submit(good, name="../evil")[0], 400)
        self.assertEqual(self.submit(good, name=".hidden")[0], 400)
        self.assertEqual(self.c.req("POST", "/api/jobs", {"clip": good})[0], 400)                          # no ranges
        self.assertEqual(self.c.req("POST", "/api/jobs", {"clip": good, "keep": "0s-1s", "cut": "2s-3s"})[0], 400)
        self.assertEqual(self.c.req("POST", "/api/jobs", {"clip": good, "keep": "banana"})[0], 400)

    def test_client_cannot_choose_where_output_goes(self):
        good = self.clip()
        st, js, _ = self.submit(good, name="pkg", dest="/tmp/evil", out="/tmp/evil.mp4", cache="/tmp/c", staging="/tmp/s")
        self.assertEqual(st, 201)
        p = self.app.store.get(js["id"])["payload"]
        self.assertEqual((p["dest"], p["cache"], p["staging"]), (self.cfg.dest, self.cfg.cache, self.cfg.staging))
        self.assertTrue(p["out"].startswith(self.cfg.output_root))
        self.assertEqual(p["name"], "pkg.mp4")


class Isolation(Env):
    def setUp(self):
        super().setUp()
        self.clipfile = self.clip()
        self.a, self.b, self.boss = Client(self.port), Client(self.port), Client(self.port)
        self.a.login("ed@news.test", "secret-pw")
        self.sb.users["b@news.test"] = ("b-pw", "editor")
        self.b.login("b@news.test", "b-pw")
        self.boss.login("boss@news.test", "boss-pw")
        self.jid = self.a.req("POST", "/api/jobs", {"clip": self.clipfile, "keep": "0s-1s", "name": "mine"})[1]["id"]

    def test_users_only_see_their_own_jobs(self):
        self.assertEqual([j["id"] for j in self.a.req("GET", "/api/jobs")[1]["jobs"]], [self.jid])
        self.assertEqual(self.b.req("GET", "/api/jobs")[1]["jobs"], [])
        self.assertEqual(self.b.req("GET", f"/api/jobs/{self.jid}")[0], 404)
        self.assertEqual(self.b.req("GET", "/api/history")[1]["jobs"], [])
        self.assertEqual(self.b.req("POST", f"/api/jobs/{self.jid}/cancel", {})[0], 404)
        self.assertEqual(self.b.req("GET", "/api/jobs?all=1")[1]["jobs"], [])           # "all" is for admins

    def test_admin_sees_everyone_and_history_says_who(self):
        jobs = self.boss.req("GET", "/api/history")[1]["jobs"]
        self.assertEqual([(j["id"], j["user"], j["name"]) for j in jobs], [(self.jid, "ed@news.test", "mine.mp4")])
        self.assertEqual(self.boss.req("GET", f"/api/jobs/{self.jid}")[0], 200)

    def test_owner_can_cancel_a_queued_job(self):
        st, js, _ = self.a.req("POST", f"/api/jobs/{self.jid}/cancel", {})
        self.assertEqual((st, js["state"]), (200, "cancelled"))
        self.assertEqual(self.a.req("POST", f"/api/jobs/{self.jid}/cancel", {})[0], 409)
        actions = [x["action"] for x in self.app.auth.audit_log()]
        self.assertIn("job submit", actions)
        self.assertIn("job cancel", actions)

    def test_live_stream_pushes_changes(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", "/api/stream", headers={"Cookie": f"ne_session={self.a.cookie}", "Host": f"127.0.0.1:{self.port}"})
        r = c.getresponse()
        self.assertEqual(r.headers["Content-Type"], "text/event-stream")

        def next_event():
            ev, data = None, None
            while True:
                line = r.fp.readline().decode().strip()
                if line.startswith("event:"):
                    ev = line[6:].strip()
                elif line.startswith("data:"):
                    data = json.loads(line[5:])
                elif line == "" and ev:
                    return ev, data
        ev, data = next_event()
        self.assertEqual((ev, [j["id"] for j in data]), ("jobs", [self.jid]))
        self.a.req("POST", f"/api/jobs/{self.jid}/cancel", {})
        ev, data = next_event()
        self.assertEqual(data[0]["state"], "cancelled")
        self.a.req("POST", "/api/logout", {})
        self.assertEqual(next_event()[0], "signedout")
        c.close()


class EndToEnd(Env):
    runner = True

    def test_edit_job_runs_and_lands_in_playout(self):
        self.c.login("ed@news.test", "secret-pw")
        clip = self.clip(seconds=8)
        st, js, _ = self.c.req("POST", "/api/jobs", {"clip": clip, "keep": "1s-5s", "name": "Flood pkg"})
        self.assertEqual(st, 201)
        end = time.time() + 120
        job = None
        while time.time() < end:
            job = self.c.req("GET", f"/api/jobs/{js['id']}")[1]
            if job["state"] in ("done", "failed", "waiting"):
                break
            time.sleep(0.3)
        self.assertEqual(job["state"], "done", job)
        self.assertEqual(sorted(p.name for p in (self.root / "play").iterdir()), ["Flood pkg.mp4", "Flood pkg.qc.txt"])
        self.assertIn("started", [e["event"] for e in job["events"]])
        self.assertEqual(self.c.req("GET", "/api/history")[1]["jobs"][0]["state"], "done")
        self.assertEqual(self.c.req("GET", "/api/health")[1], {"ok": True})


if __name__ == "__main__":
    unittest.main()


class SmartRenderSetting(Env):
    """Smart render is a server decision: on only when the config says so, never chosen by the client."""
    extra = {"smart_render": True}

    def test_payload_carries_the_server_setting(self):
        self.c.login("ed@news.test", "secret-pw")
        st, js, _ = self.c.req("POST", "/api/jobs", {"clip": self.clip(), "keep": "0s-1s", "name": "s",
                                                      "render": {"smart": False}})
        self.assertEqual(st, 201)
        self.assertEqual(self.app.store.get(js["id"])["payload"]["render"], {"smart": True})


class SmartRenderOffByDefault(Env):
    def test_no_render_settings_in_payload(self):
        self.c.login("ed@news.test", "secret-pw")
        st, js, _ = self.c.req("POST", "/api/jobs", {"clip": self.clip(), "keep": "0s-1s", "name": "s",
                                                      "render": {"smart": True}})
        self.assertEqual(st, 201)
        self.assertNotIn("render", self.app.store.get(js["id"])["payload"])


class SettingsPage(unittest.TestCase):
    def test_settings_page_is_split_into_files_the_security_policy_allows(self):
        ui = Path(__file__).parent.parent / "newsedit_core" / "ui"
        html = (ui / "settings.html").read_text()
        self.assertIn('src="settings.js"', html)
        self.assertIn('href="settings.css"', html)
        self.assertNotIn("<style", html)
        self.assertNotIn("base64", html + (ui / "settings.css").read_text())
        for s in ("ClipPilot", "Recommended"):
            self.assertIn(s, html + (ui / "settings.js").read_text())
        from newsedit_core import web
        for p in ("/settings", "/settings.js", "/settings.css"):
            self.assertIn(p, web.UI_FILES)
