"""Editing intelligence, stage 1b: reason, evidence, confidence and review flags for every piece of Auto Shots, One Block, Story Order."""
import unittest
from fractions import Fraction

from newsedit_core.autocut import CutConfig, Material, plan_auto_shots, plan_story_order
from newsedit_core.cutaudit import LOW_CONFIDENCE, audit_cut
from newsedit_core.plan import Segment

FPS = Fraction(25)


def mat(name="A", seconds=60, cuts=(0, 10, 20, 30, 40, 50, 60)):
    scenes = [(int(a * 25), int(b * 25)) for a, b in zip(cuts, cuts[1:])]
    return Material(name, FPS, int(seconds * 25), scenes)


def seg(src, a, b):
    return Segment(src, int(a * 25), int(b * 25))


def probe_of(table=None, default=(0x0F0F, 120.0, 20.0)):
    """probe(material, s, e) -> (fingerprint, luma, sharpness); `table` maps (source, round(s)) to an override."""
    table = table or {}
    return lambda m, s, e: table.get((m.source, round(s)), default)


class Pieces(unittest.TestCase):
    def test_a_clean_plan_has_no_flags_and_the_right_length(self):
        m = mat()
        segs = [seg("A", 1, 5), seg("A", 12, 16), seg("A", 31, 35)]
        probes = {("A", 1): (0x0001, 120, 20), ("A", 12): (0xFFFF0000FFFF, 130, 22), ("A", 31): (0x123456789ABC, 110, 25)}
        log, checks, notes = audit_cut([m], segs, mode="auto", plan_mode="SHOTS", requested_seconds=12, probe=probe_of(probes))
        self.assertEqual(len(log), 3)
        self.assertTrue(all(e["confidence"] == 1.0 and not e["review"] for e in log))
        self.assertTrue(checks["length_ok"])
        self.assertEqual(checks["to_review"], 0)
        self.assertIn("nothing flagged", notes[0])
        for e in log:
            self.assertTrue(e["reason"])
            self.assertIn("brightness", e["evidence"])

    def test_dark_blown_out_and_blurred_pieces_are_flagged(self):
        m = mat()
        segs = [seg("A", 1, 5), seg("A", 12, 16), seg("A", 31, 35)]
        probes = {("A", 1): (1, 10, 20), ("A", 12): (2 ** 40, 250, 20), ("A", 31): (2 ** 50, 120, 1)}
        log, checks, _ = audit_cut([m], segs, mode="auto", plan_mode="SHOTS", requested_seconds=12, probe=probe_of(probes))
        self.assertEqual([e["review"] for e in log], [True, True, True])
        self.assertEqual([e["doubts"][0] for e in log], ["too dark", "blown out", "blurred"])
        self.assertEqual(checks["picture_doubts"], 3)

    def test_close_to_a_limit_is_a_mild_doubt_not_a_flag(self):
        m = mat()
        log, _, _ = audit_cut([m], [seg("A", 1, 5)], mode="auto", plan_mode="SHOTS", probe=probe_of({("A", 1): (1, 28, 20)}))
        self.assertLess(log[0]["confidence"], 1.0)
        self.assertGreaterEqual(log[0]["confidence"], LOW_CONFIDENCE)
        self.assertFalse(log[0]["review"])

    def test_a_different_shot_that_looks_the_same_is_flagged_but_the_same_shot_is_not(self):
        m = mat()
        same = (0xAAAA5555AAAA5555, 120, 20)
        segs = [seg("A", 1, 5), seg("A", 6, 9), seg("A", 22, 26)]          # pieces 1 and 2: same shot (0-10); piece 3: shot 20-30
        log, _, _ = audit_cut([m], segs, mode="auto", plan_mode="SHOTS", probe=probe_of({("A", 1): same, ("A", 6): same, ("A", 22): same}))
        self.assertFalse(log[1]["review"])
        self.assertTrue(log[2]["review"])
        self.assertEqual(log[2]["evidence"]["looks_like_piece"], 1)

    def test_footage_used_twice_is_flagged(self):
        m = mat()
        probes = {("A", 1): (1, 120, 20), ("A", 3): (2 ** 33, 120, 20)}
        log, checks, _ = audit_cut([m], [seg("A", 1, 5), seg("A", 3, 7)], mode="auto", plan_mode="SHOTS", probe=probe_of(probes))
        self.assertTrue(log[1]["review"])
        self.assertEqual(checks["repeated_footage"], 1)

    def test_a_protected_part_is_kept_and_not_second_guessed(self):
        m = mat()
        keeps = {"A": [(1 * 25, 5 * 25)]}
        log, _, _ = audit_cut([m], [seg("A", 1, 5)], mode="auto", plan_mode="SHOTS", keeps=keeps, probe=probe_of({("A", 1): (1, 10, 20)}))
        self.assertTrue(log[0]["evidence"]["protected"])
        self.assertFalse(log[0]["review"])
        self.assertIn("protected", log[0]["reason"])
        self.assertIn("too dark", log[0]["doubts"])                     # the evidence is still shown

    def test_length_off_by_more_than_a_second_is_reported(self):
        m = mat()
        _, checks, notes = audit_cut([m], [seg("A", 1, 5)], mode="story_order", plan_mode="ORDER", requested_seconds=10, probe=probe_of())
        self.assertFalse(checks["length_ok"])
        self.assertIn("OUT OF LENGTH", notes[0])

    def test_an_original_shot_change_inside_a_piece_is_a_mild_doubt(self):
        m = mat()
        log, _, _ = audit_cut([m], [seg("A", 8, 14)], mode="auto", plan_mode="SHOTS", probe=probe_of())
        self.assertEqual(log[0]["evidence"]["shot_changes_inside"], 1)
        self.assertFalse(log[0]["review"])

    def test_one_block_pieces_are_whole_shots(self):
        m = mat()
        log, checks, _ = audit_cut([m], [seg("A", 0, 10), seg("A", 10, 20)], mode="block", plan_mode="SPLIT",
                                   probe=probe_of({("A", 0): (1, 120, 20), ("A", 10): (2 ** 41, 120, 20)}))
        self.assertTrue(all("whole shot" in e["reason"] for e in log))
        self.assertNotIn("length_ok", checks)

    def test_unmeasurable_picture_is_said_not_hidden(self):
        m = mat()
        log, _, _ = audit_cut([m], [seg("A", 1, 5)], mode="auto", plan_mode="SHOTS", probe=probe_of(default=(None, None, None)))
        self.assertIn("the picture could not be measured", log[0]["doubts"])
        self.assertFalse(log[0]["review"])

    def test_same_input_same_log(self):
        m = mat()
        segs = [seg("A", 1, 5), seg("A", 12, 16)]
        a = audit_cut([m], segs, mode="auto", plan_mode="SHOTS", requested_seconds=8, probe=probe_of())
        b = audit_cut([m], segs, mode="auto", plan_mode="SHOTS", requested_seconds=8, probe=probe_of())
        self.assertEqual(a, b)


class LeftOut(unittest.TestCase):
    def test_auto_shots_lists_the_shots_it_dropped_and_why(self):
        m = mat()
        sigs = {0: 0x1111222233334444, 10: 0xFFFF0000FFFF0000, 20: 0x0F0F0F0F0F0F0F0F,
                30: 0x1111222233334444, 40: 0xA5A5A5A5A5A5A5A5, 50: 0xC3C3C3C3C3C3C3C3}   # shot 30 looks like shot 0

        def probe(material, s, e):                                    # shot 20-30 is too dark
            return (sigs[round(s)], 8 if round(s) == 20 else 120, 20)
        plan = plan_auto_shots([m], 20, CutConfig(), "skip", probe=probe, seed=1)
        why = {(e["from_s"], e["to_s"]): e["why"] for e in plan.left_out}
        self.assertEqual(set(why), {(30.0, 40.0), (20.0, 30.0)})
        self.assertEqual(why[(30.0, 40.0)], "looks like an earlier shot")
        self.assertIn("flagged by the picture check", why[(20.0, 30.0)])
        used = {(sg.source, sg.in_frame // 250) for sg in plan.segments}       # nothing from the two dropped shots
        self.assertFalse(any(sh in (2, 3) for _, sh in used))

    def test_story_order_lists_shots_with_no_room(self):
        m = mat(cuts=(0, 10, 20, 30, 40, 50, 60))
        plan = plan_story_order([m], 8, CutConfig())
        self.assertTrue(plan.left_out)
        self.assertTrue(all(e["why"] == "no room left in the length asked" for e in plan.left_out))


if __name__ == "__main__":
    unittest.main()
