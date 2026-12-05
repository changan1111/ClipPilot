import http.client
import json
import shutil
import subprocess
import time
import unittest
from pathlib import Path

from tests.golden import make_scratch_picture, make_sound_recording
from tests.test_web import Client, Env

UI = Path(__file__).resolve().parent.parent / "newsedit_core" / "ui"


class UiFiles(unittest.TestCase):
    def test_javascript_parses_and_helpers_pass_their_tests(self):
        if shutil.which("node") is None:
            self.skipTest("node is not installed")
        for f in ("app.js", "waveform.js"):
            r = subprocess.run(["node", "--check", str(UI / f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run(["node", str(Path(__file__).with_name("waveform.test.js"))], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_page_uses_only_its_own_scripts_and_has_the_review_controls(self):
        html = (UI / "index.html").read_text()
        for needle in ('src="/waveform.js"', 'src="/app.js"', 'id="sound"', 'id="checkSync"', 'id="overview"',
                       'id="detail"', 'id="confirm"', 'id="lagMs"'):
            self.assertIn(needle, html)
        self.assertNotIn("<script>", html)
        self.assertNotIn("style=", html)                                   # the page's CSP forbids inline styles
        self.assertLess(html.index("waveform.js"), html.index("app.js"))    # helpers load first


class SyncWeb(Env):
    runner = True

    def setUp(self):
        super().setUp()
        media = self.root / "media"
        self.pic, self.wav, self.other = media / "pic.mp4", media / "rec.wav", media / "other.wav"
        make_scratch_picture(self.pic)
        make_sound_recording(self.wav, lag=0.72)
        make_sound_recording(self.other, lag=0.2, seed=99)
        self.c.login("ed@news.test", "secret-pw")

    def wait(self, client, jid, states=("done", "failed", "waiting", "cancelled")):
        end, job = time.time() + 120, None
        while time.time() < end:
            job = client.req("GET", f"/api/jobs/{jid}")[1]
            if job["state"] in states:
                return job
            time.sleep(0.2)
        self.fail(f"job did not finish: {job}")

    def sync(self, audio=None, client=None):
        return (client or self.c).req("POST", "/api/sync", {"clip": str(self.pic), "audio": str(audio or self.wav)})

    def test_sync_check_returns_review_data_and_waveform_windows(self):
        st, js, _ = self.sync()
        self.assertEqual(st, 201)
        job = self.wait(self.c, js["id"])
        self.assertEqual(job["state"], "done", job)
        d = job["sync"]
        self.assertAlmostEqual(d["lag_seconds"], 0.72, delta=0.002)
        self.assertTrue(d["confident"])
        self.assertIn("confidence", job["message"])
        self.assertNotIn("_wavs", json.dumps(job))                        # server paths never reach the browser
        st, w, _ = self.c.req("GET", f"/api/jobs/{js['id']}/wave?clip=target&start=0.5&dur=2&n=200")
        self.assertEqual(st, 200)
        self.assertEqual(len(w["peaks"]), 200)
        self.assertEqual(self.c.req("GET", "/api/jobs")[1]["jobs"][0]["kind"], "sync")

    def test_unrelated_sound_comes_back_for_review(self):
        job = self.wait(self.c, self.sync(self.other)[1]["id"])
        self.assertEqual(job["state"], "done")
        self.assertTrue(job["sync"]["needs_review"])
        self.assertIn("LOW CONFIDENCE", job["message"])

    def test_waveform_endpoint_guards(self):
        jid = self.sync()[1]["id"]
        self.wait(self.c, jid)
        base = f"/api/jobs/{jid}/wave"
        for q in ("?clip=ref&start=0&dur=1", "?clip=target&start=abc&dur=1", "?clip=target&start=0&dur=0",
                  "?clip=target&start=0&dur=1&n=5", "?clip=target&dur=1", "?clip=../../etc&start=0&dur=1"):
            self.assertEqual(self.c.req("GET", base + q)[0], 400, q)
        self.sb.users["b@news.test"] = ("b-pw", "editor")
        b = Client(self.port)
        b.login("b@news.test", "b-pw")
        self.assertEqual(b.req("GET", base + "?clip=target&start=0&dur=1")[0], 404)       # not their job
        boss = Client(self.port)
        boss.login("boss@news.test", "boss-pw")
        self.assertEqual(boss.req("GET", base + "?clip=target&start=0&dur=1")[0], 200)    # admins may look
        self.assertEqual(self.c.req("GET", "/api/jobs/99999/wave?clip=target&start=0&dur=1")[0], 404)
        edit = self.c.req("POST", "/api/jobs", {"clip": str(self.pic), "keep": "0s-1s", "name": "e1"})[1]["id"]
        self.assertEqual(self.c.req("GET", f"/api/jobs/{edit}/wave?clip=target&start=0&dur=1")[0], 404)

    def test_sync_inputs_must_be_in_media_folders(self):
        secret = self.root / "outside" / "x.wav"
        make_sound_recording(secret)
        self.assertEqual(self.sync(secret)[0], 400)
        self.assertEqual(self.c.req("POST", "/api/sync", {"clip": "/etc/passwd", "audio": str(self.wav)})[0], 400)
        self.assertEqual(self.c.req("POST", "/api/sync", {"clip": str(self.pic)})[0], 400)
        self.assertEqual(Client(self.port).req("POST", "/api/sync", {"clip": str(self.pic), "audio": str(self.wav)})[0], 401)

    def test_edit_with_sound_needs_a_confirmed_offset(self):
        post = lambda **kw: self.c.req("POST", "/api/jobs", {"clip": str(self.pic), "keep": "1s-3s", "name": "n", **kw})
        self.assertEqual(post(audio=str(self.wav))[0], 400)                          # no offset
        self.assertEqual(post(audio=str(self.wav), audio_lag_ms="720")[0], 400)      # text, not a number
        self.assertEqual(post(audio=str(self.wav), audio_lag_ms=True)[0], 400)
        self.assertEqual(post(audio=str(self.wav), audio_lag_ms=999999)[0], 400)     # beyond two minutes
        self.assertEqual(post(audio_lag_ms=720)[0], 400)                             # offset without a sound clip
        self.assertEqual(post(audio=str(self.root / "outside" / "nope.wav"), audio_lag_ms=1)[0], 400)
        st, js, _ = post(audio=str(self.wav), audio_lag_ms=720)
        self.assertEqual(st, 201)
        p = self.app.store.get(js["id"])["payload"]
        self.assertEqual((p["audio"], p["audio_lag_ms"]), (str(self.wav.resolve()), 720.0))
        boss = Client(self.port)
        boss.login("boss@news.test", "boss-pw")
        self.assertIn("with sound from rec.wav at +720.0 ms", json.dumps(boss.req("GET", "/api/audit")[1]))

    def test_edit_with_confirmed_sync_lands_in_playout_with_the_separate_sound(self):
        quiet = self.root / "media" / "quiet.wav"                          # about -23 LUFS, as playout requires
        make_sound_recording(quiet, lag=0.72, gain=0.178)
        sync = self.wait(self.c, self.sync(quiet)[1]["id"])["sync"]
        st, js, _ = self.c.req("POST", "/api/jobs", {"clip": str(self.pic), "keep": "1s-5s", "name": "Synced pkg",
                                                      "audio": str(quiet), "audio_lag_ms": sync["lag_ms"]})
        self.assertEqual(st, 201)
        job = self.wait(self.c, js["id"])
        self.assertEqual(job["state"], "done", job)
        names = sorted(p.name for p in (self.root / "play").iterdir())
        self.assertEqual(names, ["Synced pkg.mp4", "Synced pkg.qc.txt"])
        self.assertIn("sound from S", (self.root / "play" / "Synced pkg.qc.txt").read_text())

    def test_edit_with_an_offset_the_sound_cannot_cover_fails_with_a_clear_reason(self):
        st, js, _ = self.c.req("POST", "/api/jobs", {"clip": str(self.pic), "keep": "0s-4s", "name": "bad",
                                                      "audio": str(self.wav), "audio_lag_ms": -2000})
        job = self.wait(self.c, js["id"])
        self.assertEqual(job["state"], "failed")
        self.assertIn("does not cover", job["error"])
        self.assertEqual(job["attempts"], 1)                                          # retrying cannot help
        self.assertEqual(list((self.root / "play").iterdir()), [])


class StaticFiles(Env):
    def test_waveform_script_is_served_with_the_security_headers(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port)
        conn.request("GET", "/waveform.js")
        r = conn.getresponse()
        body = r.read().decode()
        self.assertEqual(r.status, 200)
        self.assertTrue(r.getheader("Content-Type").startswith("text/javascript"))
        self.assertIn("script-src 'self'", r.getheader("Content-Security-Policy"))
        self.assertIn("Waveform", body)


if __name__ == "__main__":
    unittest.main()
