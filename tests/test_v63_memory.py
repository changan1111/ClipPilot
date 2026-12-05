"""V6.3: edit memory: what editors marked right or wrong before shapes the next Auto Shots plan for the same footage."""
import tempfile
import unittest
from pathlib import Path

from newsedit_core.auth import Auth
from newsedit_core.autocut import CutConfig
from newsedit_core.editorial import EditorialConfig, apply_memory, plan_auto_shots_scored, Shot
from tests.scenarios import Footage, shot, sig
from tests import test_web as tw

CFG = CutConfig()


def plan(memory, secs=24, ec=None):
    f = Footage({"a": [shot(6, sig(f"a{i}")) for i in range(6)], "b": [shot(6, sig(f"b{i}")) for i in range(6)]})
    return plan_auto_shots_scored(f.materials(), secs, CFG, "use", {}, f.probe, f.motion, ec=ec, memory=memory), f


def chosen(p):
    return {(d["source"], d["shot_from_s"]) for d in p.decisions if d["decision"] == "selected"}


class Editorial(unittest.TestCase):
    def test_a_shot_marked_wrong_is_pushed_back_when_there_is_other_footage(self):
        base, _ = plan([])
        victim = sorted(chosen(base))[0]
        p, _ = plan([{"source": victim[0], "start": victim[1], "end": victim[1] + 6, "verdict": "reject"}])
        self.assertNotIn(victim, chosen(p))
        self.assertEqual(p.stats["memory_wrong"], 1)

    def test_a_shot_marked_wrong_is_still_used_when_it_is_needed(self):
        f = Footage({"a": [shot(6, sig("x")), shot(6, sig("y"))]})
        p = plan_auto_shots_scored(f.materials(), 12, CFG, "use", {}, f.probe, f.motion,
                                   memory=[{"source": "a", "start": 0, "end": 6, "verdict": "reject"}])
        self.assertIn(("a", 0.0), chosen(p))                                           # all the footage is needed: never banned
        why = " ".join(r for d in p.decisions if d["decision"] == "selected" and d["shot_from_s"] == 0.0 for r in d["reasons"])
        self.assertIn("marked this part of the footage wrong", why)

    def test_a_shot_marked_right_is_favoured_and_the_reason_says_so(self):
        base, _ = plan([])
        spare = next(d for d in base.decisions if d["decision"] == "rejected" and d["code"] == "not_needed")
        p, _ = plan([{"source": spare["source"], "start": spare["from_s"], "end": spare["to_s"], "verdict": "accept"}])
        self.assertIn((spare["source"], spare["from_s"]), chosen(p))
        why = " ".join(r for d in p.decisions if d["decision"] == "selected" for r in d["reasons"])
        self.assertIn("marked this part of the footage right", why)

    def test_nothing_is_learned_across_different_footage_and_the_newest_verdict_wins(self):
        shots = [Shot(0, "a", 0.0, 6.0), Shot(1, "b", 0.0, 6.0)]
        apply_memory(shots, [{"source": "c", "start": 0, "end": 6, "verdict": "reject"}], EditorialConfig())
        self.assertEqual([s.mem for s in shots], [0, 0])
        apply_memory(shots, [{"source": "a", "start": 1, "end": 5, "verdict": "accept"}, {"source": "a", "start": 0, "end": 6, "verdict": "reject"}],
                     EditorialConfig())
        self.assertEqual(shots[0].mem, 1)                                              # newest first: the first row wins
        apply_memory([shots[1]], [{"source": "b", "start": 5.5, "end": 9, "verdict": "reject"}], EditorialConfig())
        self.assertEqual(shots[1].mem, 0)                                              # barely touches the shot: not the same part

    def test_no_memory_changes_nothing(self):
        a, _ = plan(None)
        b, _ = plan([])
        self.assertEqual([(s.source, s.in_frame, s.out_frame) for s in a.segments], [(s.source, s.in_frame, s.out_frame) for s in b.segments])


class Storage(unittest.TestCase):
    def test_rows_are_per_clip_newest_first_and_frozen_at_asof(self):
        t = [100.0]
        with tempfile.TemporaryDirectory() as d:
            au = Auth(Path(d) / "a.db", clock=lambda: t[0])
            au.memory_add("e", 1, 1, "/m/a.mp4", 0, 5, "reject")
            t[0] = 200.0
            au.memory_add("e", 1, 2, "/m/a.mp4", 5, 9, "accept")
            au.memory_add("e", 1, 3, "/m/other.mp4", 0, 5, "reject")
            t[0] = 300.0
            rows = au.memory_rows(["/m/a.mp4"])
            self.assertEqual([r["verdict"] for r in rows], ["accept", "reject"])
            self.assertEqual([r["verdict"] for r in au.memory_rows(["/m/a.mp4"], asof=150.0)], ["reject"])
            self.assertEqual(au.memory_rows([]), [])
            au.memory_add("e", 1, 1, "/m/a.mp4", 0, 5, "accept")                        # a second verdict replaces the first
            self.assertEqual(sorted(r["verdict"] for r in au.memory_rows(["/m/a.mp4"])), ["accept", "accept"])


class WebMemory(tw.Env):
    runner = True

    def setUp(self):
        super().setUp()
        self.c.login("ed@news.test", "secret-pw")
        self.a, self.b = self.clip("a.mp4", seconds=8), self.clip("b.mp4", seconds=8)

    def wait(self, jid, timeout=240):
        import time
        end = time.time() + timeout
        while time.time() < end:
            j = self.c.req("GET", f"/api/jobs/{jid}")[1]
            if j["state"] in ("done", "failed", "cancelled"):
                return j
            time.sleep(0.3)
        self.fail("job did not finish")

    def plan_job(self, mode="auto", **kw):
        body = {"mode": mode, "clips": [self.a, self.b], "dur": "8", "name": "Flood", "output": "plan"}
        body.update(kw)
        st, js, _ = self.c.req("POST", "/api/auto", body)
        self.assertEqual(st, 201, js)
        j = self.wait(js["id"])
        self.assertEqual(j["state"], "done", j.get("error"))
        return js["id"], j["plan"]

    def test_a_verdict_is_remembered_with_its_footage_and_reaches_the_next_plan(self):
        jid, plan = self.plan_job()
        self.assertIn("memory_asof", plan)
        self.assertEqual(self.app.store.get(jid)["payload"]["memory"], [])
        piece = plan["pieces"][0]
        self.assertEqual(self.c.req("POST", "/api/feedback", {"job_id": jid, "pieces": [{"piece": 1, "verdict": "reject"}]})[0], 200)
        row = self.db().execute("select * from shot_memory where job_id=? and piece=1", (jid,)).fetchone()
        self.assertEqual((Path(row["path"]).stem, row["verdict"], row["user"]), (piece["source"], "reject", "ed@news.test"))
        self.assertAlmostEqual(row["start"], piece["start"], places=2)
        self.assertAlmostEqual(row["end"], piece["start"] + piece["seconds"], places=2)
        jid2, plan2 = self.plan_job()
        mem = self.app.store.get(jid2)["payload"]["memory"]
        self.assertEqual([(m["verdict"], m["path"]) for m in mem], [("reject", row["path"])])

    def test_the_plan_can_be_repeated_exactly_and_memory_can_be_switched_off(self):
        jid, plan = self.plan_job()
        asof = plan["memory_asof"]
        self.c.req("POST", "/api/feedback", {"job_id": jid, "pieces": [{"piece": 1, "verdict": "reject"}]})
        j_old, _ = self.plan_job(memory_asof=asof)                        # what the editor previewed: frozen before the verdict
        self.assertEqual(self.app.store.get(j_old)["payload"]["memory"], [])
        j_off, _ = self.plan_job(memory=False)
        self.assertNotIn("memory", self.app.store.get(j_off)["payload"])

    def test_only_auto_shots_plans_are_remembered(self):
        jid, _ = self.plan_job(mode="story_order")
        self.c.req("POST", "/api/feedback", {"job_id": jid, "pieces": [{"piece": 1, "verdict": "reject"}]})
        self.assertEqual(self.db().execute("select count(*) n from shot_memory").fetchone()["n"], 0)
        self.assertEqual(self.db().execute("select count(*) n from feedback").fetchone()["n"], 1)


if __name__ == "__main__":
    unittest.main()
