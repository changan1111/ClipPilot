"""Step 1 of the review loop: flagged pieces shown on the strip, and editors' verdicts (right / wrong) stored for real accuracy."""
import tempfile
import time
import unittest
from pathlib import Path

from newsedit_core.auth import Auth
from newsedit_core.jobs import _piece_items
from tests import test_web as tw


class PieceItems(unittest.TestCase):
    def test_automatic_plan_decisions_are_matched_by_time(self):
        pieces = [{"seconds": 4.0}, {"seconds": 6.0}]
        decisions = [{"programme_from_s": 0.0, "seconds": 4.0, "reason": "a", "confidence": 1.0, "review": False},
                     {"programme_from_s": 4.0, "seconds": 6.0, "reason": "b", "confidence": 0.3, "review": True, "doubts": ["too dark"]}]
        items = _piece_items(pieces, decisions)
        self.assertEqual([i["piece"] for i in items], [1, 2])
        self.assertEqual((items[1]["reason"], items[1]["review"], items[1]["doubts"]), ("b", True, ["too dark"]))

    def test_interview_decisions_use_their_own_time_fields(self):
        pieces = [{"seconds": 10.0}, {"seconds": 10.0}]
        decisions = [{"from_s": 0.0, "to_s": 10.2, "reason": "A speaks", "confidence": 0.9, "review": False},
                     {"from_s": 10.2, "to_s": 20.0, "reason": "B speaks", "confidence": 0.4, "review": True, "cut_in": "during speech"}]
        items = _piece_items(pieces, decisions)
        self.assertEqual(items[0]["reason"], "A speaks")
        self.assertEqual(items[1]["cut_in"], "during speech")

    def test_a_plan_without_decisions_still_lists_its_pieces(self):
        items = _piece_items([{"seconds": 3.0}], [])
        self.assertEqual(items, [{"piece": 1}])


class VerdictStore(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.a = Auth(str(Path(self._t.name) / "a.db"))

    def tearDown(self):
        self._t.cleanup()

    def test_summary_groups_by_mode_and_confidence_and_a_second_verdict_replaces_the_first(self):
        self.a.feedback_add("ed", 1, "interview", 1, "accept", 0.95, False, "r")
        self.a.feedback_add("ed", 1, "interview", 2, "reject", 0.4, True, "r")
        self.a.feedback_add("ed", 1, "interview", 2, "accept", 0.4, True, "r")     # changed his mind
        self.a.feedback_add("ed", 2, "auto", 1, "reject", None, False, "r")
        s = {(r["mode"], r["confidence"]): r for r in self.a.feedback_summary()}
        self.assertEqual(s[("interview", "high (0.8 and over)")]["accept_rate"], 1.0)
        self.assertEqual(s[("interview", "low (under 0.55)")]["accepted"], 1)
        self.assertEqual(s[("interview", "low (under 0.55)")]["rejected"], 0)
        self.assertEqual(s[("auto", "unknown")]["accept_rate"], 0.0)


class FeedbackApi(tw.Env):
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

    def plan_job(self):
        a, b = self.clip("a.mp4", seconds=8), self.clip("b.mp4", seconds=8)
        st, js, _ = self.c.req("POST", "/api/auto", {"mode": "story_order", "clips": [a, b], "dur": "8", "name": "Flood", "output": "plan"})
        self.assertEqual(st, 201)
        j = self.wait(js["id"])
        self.assertEqual(j["state"], "done", j.get("error"))
        return js["id"], j["plan"]

    def test_the_plan_carries_one_review_item_per_piece(self):
        _, plan = self.plan_job()
        self.assertEqual([i["piece"] for i in plan["items"]], list(range(1, len(plan["pieces"]) + 1)))
        self.assertTrue(all("reason" in i and "confidence" in i for i in plan["items"]))

    def test_verdicts_are_saved_with_the_confidence_read_from_the_stored_plan(self):
        jid, plan = self.plan_job()
        st, js, _ = self.c.req("POST", "/api/feedback", {"job_id": jid, "pieces": [{"piece": 1, "verdict": "accept"},
                                                                                   {"piece": 1, "verdict": "reject", "note": "dark"}]})
        self.assertEqual((st, js), (200, {"saved": 2}))
        row = self.db().execute("select * from feedback where job_id=? and piece=1", (jid,)).fetchone()
        self.assertEqual(row["verdict"], "reject")
        self.assertEqual(row["note"], "dark")
        self.assertEqual(row["mode"], "story_order")
        self.assertAlmostEqual(row["confidence"], plan["items"][0]["confidence"])
        self.assertEqual(row["user"], "ed@news.test")

    def test_bad_requests_are_refused(self):
        jid, plan = self.plan_job()
        ok = {"piece": 1, "verdict": "accept"}
        self.assertEqual(self.c.req("POST", "/api/feedback", {"job_id": "1", "pieces": [ok]})[0], 400)
        self.assertEqual(self.c.req("POST", "/api/feedback", {"job_id": jid, "pieces": []})[0], 400)
        self.assertEqual(self.c.req("POST", "/api/feedback", {"job_id": jid, "pieces": [{"piece": 99, "verdict": "accept"}]})[0], 400)
        self.assertEqual(self.c.req("POST", "/api/feedback", {"job_id": jid, "pieces": [{"piece": 1, "verdict": "maybe"}]})[0], 400)
        self.assertEqual(self.c.req("POST", "/api/feedback", {"job_id": jid, "pieces": [{"piece": True, "verdict": "accept"}]})[0], 400)
        self.assertEqual(self.c.req("POST", "/api/feedback", {"job_id": 9999, "pieces": [ok]})[0], 404)
        self.assertEqual(self.c.req("POST", "/api/feedback", {"job_id": jid, "pieces": [ok]}, origin="http://evil.test")[0], 403)
        self.assertEqual(self.db().execute("select count(*) n from feedback").fetchone()["n"], 0)

    def test_nobody_can_judge_another_editors_plan_but_an_admin_can(self):
        jid, _ = self.plan_job()
        boss = tw.Client(self.port)
        boss.login("boss@news.test", "boss-pw")
        other = tw.Client(self.port)
        self.sb.users["kim@news.test"] = ("kim-pw", "editor")
        other.login("kim@news.test", "kim-pw")
        v = {"job_id": jid, "pieces": [{"piece": 1, "verdict": "accept"}]}
        self.assertEqual(other.req("POST", "/api/feedback", v)[0], 404)
        self.assertEqual(boss.req("POST", "/api/feedback", v)[0], 200)

    def test_the_summary_is_for_admins_only(self):
        jid, _ = self.plan_job()
        self.c.req("POST", "/api/feedback", {"job_id": jid, "pieces": [{"piece": 1, "verdict": "accept"}]})
        self.assertEqual(self.c.req("GET", "/api/feedback/summary")[0], 403)
        boss = tw.Client(self.port)
        boss.login("boss@news.test", "boss-pw")
        st, js, _ = boss.req("GET", "/api/feedback/summary")
        self.assertEqual(st, 200)
        self.assertEqual(sum(r["accepted"] for r in js["feedback"]), 1)


class InterviewReview(tw.Env):
    runner = True

    def test_an_interview_plan_lists_its_shots_with_reasons_and_takes_verdicts(self):
        import shutil
        import subprocess
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg needed")
        a_sp, b_sp = "(between(t,0,9.7)+between(t,20.3,29.7))", "(between(t,10.3,19.7)+between(t,30.3,40))"
        exprs = {"A": f"0.004+0.6*{a_sp}+0.05*{b_sp}", "B": f"0.004+0.6*{b_sp}+0.05*{a_sp}", "C": f"0.01+0.7*({a_sp}+{b_sp})"}
        paths = []
        for name, colour in (("A", "blue"), ("B", "red"), ("C", "green")):
            out = self.root / "media" / f"cam{name}.mp4"
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=c={colour}:s=640x360:r=25:d=40",
                            "-f", "lavfi", "-i", "anoisesrc=d=40:c=pink:r=48000:a=0.5", "-filter_complex",
                            f"[1:a]volume='{exprs[name]}':eval=frame[a]", "-map", "0:v", "-map", "[a]", "-t", "40", "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", "-c:a", "aac", str(out)], check=True)
            paths.append(str(out))
        self.c.login("ed@news.test", "secret-pw")
        st, js, _ = self.c.req("POST", "/api/auto", {"mode": "interview", "clips": paths, "name": "Mayor", "wide": 2, "insync": True,
                                                    "output": "plan"})
        self.assertEqual(st, 201, js)
        end = time.time() + 240
        while time.time() < end:
            j = self.c.req("GET", f"/api/jobs/{js['id']}")[1]
            if j["state"] in ("done", "failed", "cancelled"):
                break
            time.sleep(0.3)
        self.assertEqual(j["state"], "done", j.get("error"))
        plan = j["plan"]
        self.assertEqual(len(plan["items"]), len(plan["pieces"]))
        self.assertTrue(all(i["reason"] and i["confidence"] is not None for i in plan["items"]))
        self.assertEqual(plan["checks"]["cuts_in_pause"], 3)
        self.assertEqual(plan["checks"]["to_review"], 0)
        st, out, _ = self.c.req("POST", "/api/feedback", {"job_id": js["id"], "pieces": [{"piece": 2, "verdict": "reject", "note": "late"}]})
        self.assertEqual((st, out), (200, {"saved": 1}))
        self.assertEqual(self.db().execute("select mode, verdict from feedback").fetchone()["mode"], "interview")


class ScreenWiring(unittest.TestCase):
    def test_the_screen_has_the_review_panel_and_calls_the_api(self):
        ui = Path(__file__).resolve().parent.parent / "newsedit_core" / "ui"
        js, html = (ui / "app.js").read_text(), (ui / "index.html").read_text()
        for needle in ("/api/feedback", "startReview", "selectPiece", "reviewState"):
            self.assertIn(needle, js)
        for needle in ("pieceReview", "pOk", "pBad", "pRest", "verdictBox", "verdictTable"):
            self.assertIn(needle, html)
        self.assertIn("loadVerdicts", js)


if __name__ == "__main__":
    unittest.main()
