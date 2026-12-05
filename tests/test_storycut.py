import unittest
from types import SimpleNamespace as NS

from tests.test_autocut import mat, fake_probe
from newsedit_core.autocut import CutConfig, plan_edl
from newsedit_core.storycut import Statement
from newsedit_core.words import Word
from newsedit_core import brief

R = lambda: NS(manifest={"key": "k", "source": "/x.mp4"})
ENDS = [330.2, 338.9, 347.0, 352.4, 361.8, 370.5, 379.9, 388.1, 396.6, 404.0, 412.7, 421.3, 430.2]


class StatementCut(unittest.TestCase):
    def cut(self, dur, st=None, **kw):
        m = mat("A", [12] * 27 + [109])
        return plan_edl("t", [m], {"A": R()}, "auto", dur, CutConfig(), {}, "use", strategy="scored", probe=fake_probe(),
                        statement=st or Statement("A", 324.0, 432.0, ENDS), **kw)

    def test_short_length_is_picture_only(self):
        edl, plan = self.cut(20)
        self.assertNotEqual(plan.mode, "STATEMENT")
        self.assertIn("statement_skipped", plan.stats)
        self.assertTrue(all(s.out_frame <= 324 * 25 for s in edl.segments))

    def test_long_length_is_picture_then_statement_ending_on_a_sentence(self):
        edl, plan = self.cut(60)
        self.assertEqual(edl.total_frames, 60 * 25)
        last = edl.segments[-1]
        self.assertEqual(last.in_frame, 324 * 25)
        self.assertIn(round(last.out_frame / 25, 1), ENDS)
        self.assertTrue(all(s.out_frame <= 324 * 25 for s in edl.segments[:-1]))      # picture comes first and never from inside it

    def test_time_is_not_added_unless_accepted(self):
        edl, plan = self.cut(60)
        self.assertEqual(edl.total_frames, 1500)
        self.assertIn("offer_longer", plan.stats)
        edl2, plan2 = self.cut(60, accept_over=True)
        self.assertGreater(edl2.total_frames, 1500)
        self.assertLessEqual(edl2.total_frames, 1500 + 15 * 25)

    def test_unknown_sentence_ends_are_flagged(self):
        _, plan = self.cut(60, Statement("A", 324.0, 432.0, []))
        self.assertTrue(plan.stats.get("mid_speech"))

    def test_picture_has_no_adjacent_chunks_of_one_shot(self):
        m = mat("A", [12] * 27 + [109])
        edl, _ = plan_edl("t", [m], {"A": R()}, "auto", 60, CutConfig(), {}, "use", strategy="scored", probe=fake_probe())
        s = sorted(round(x.in_frame / 25) for x in edl.segments)
        self.assertFalse([1 for a, b in zip(s, s[1:]) if b - a <= 4])


class Brief(unittest.TestCase):
    def test_proposes_the_talking_span_not_the_sparse_shouting(self):
        ws = [Word(10 + 4.0 * i, 10.6 + 4.0 * i, "slogan", 0.6) for i in range(6)]
        t = 324.0
        while t < 400:
            for k in range(7):
                ws.append(Word(t, t + 0.35, "w%d" % k + ("." if k == 6 else ""), 0.8))
                t += 0.4
            t += 1.0
        p = brief.propose(ws)
        self.assertAlmostEqual(p["start"], 324.0, places=1)
        self.assertGreater(len(p["sentence_ends"]), 5)
        self.assertIsNone(brief.propose(ws[:6]))


if __name__ == "__main__":
    unittest.main()
