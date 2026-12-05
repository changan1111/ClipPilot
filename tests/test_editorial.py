"""V6: the editorial layer. Baseline regression against V5.4, determinism, explanations, Story Order warnings, fallbacks."""
import copy
import json
import sys
import time
import unittest
from fractions import Fraction
from pathlib import Path

from newsedit_core.autocut import CutConfig, plan_auto_shots, plan_block_split, plan_edl, plan_story_order
from newsedit_core.editorial import EditorialConfig, Relevance, notes_from_items, plan_auto_shots_scored, review_story_order, tokens
from newsedit_core.plan import PlanError
from tests.scenarios import Footage, near, scenarios, shot, sig

BASE = json.loads((Path(__file__).with_name("baseline_v54.json")).read_text())
CFG = CutConfig()


class Res:                                              # just enough of a ConformResult for EDL.add_source
    def __init__(self, name):
        self.manifest = {"key": name, "source": f"/x/{name}.mp4"}


def snap(plan):
    return {"mode": plan.mode, "segments": [[s.source, s.in_frame, s.out_frame] for s in plan.segments],
            "left_out": plan.left_out, "stats": plan.stats}


def secs(plan):
    return sum(s.length for s in plan.segments) / 25


def scored(sc, **kw):
    f = sc["footage"]
    return plan_auto_shots_scored(f.materials(), sc["secs"], CFG, sc["quality"], sc["keeps"], f.probe, f.motion, **kw)


class BaselineRegression(unittest.TestCase):
    """V5.4's behaviour is frozen in baseline_v54.json (made by make_baseline.py from the untouched V5.4 code)."""

    def test_one_block_is_unchanged(self):
        for sc in scenarios():
            with self.subTest(sc["name"]):
                self.assertEqual(snap(plan_block_split(sc["footage"].materials())), BASE[sc["name"]]["one_block"])

    def test_story_order_plan_is_unchanged(self):
        for sc in scenarios():
            with self.subTest(sc["name"]):
                self.assertEqual(snap(plan_story_order(sc["footage"].materials(), sc["secs"], CFG, sc["keeps"])), BASE[sc["name"]]["story_order"])

    def test_story_order_through_plan_edl_keeps_the_same_segments_with_review_on(self):
        for sc in scenarios():
            with self.subTest(sc["name"]):
                f, mats = sc["footage"], sc["footage"].materials()
                edl, plan = plan_edl("t", mats, {m.source: Res(m.source) for m in mats}, "story_order", sc["secs"], CFG, sc["keeps"],
                                     probe=f.probe, motion_probe=f.motion)
                self.assertEqual([[s.source, s.in_frame, s.out_frame] for s in plan.segments], BASE[sc["name"]]["story_order"]["segments"])
                self.assertEqual([[s.source, s.in_frame, s.out_frame] for s in edl.segments], BASE[sc["name"]]["story_order"]["segments"])

    def test_auto_shots_v54_strategy_is_unchanged(self):
        for sc in scenarios():
            for seed in (1, 7):
                with self.subTest(sc["name"], seed=seed):
                    f, mats = sc["footage"], sc["footage"].materials()
                    edl, plan = plan_edl("t", mats, {m.source: Res(m.source) for m in mats}, "auto", sc["secs"], CFG, sc["keeps"], sc["quality"],
                                         probe=f.probe, seed=seed, strategy="v54")
                    want = BASE[sc["name"]][f"auto_v54_seed{seed}"]
                    self.assertEqual([[s.source, s.in_frame, s.out_frame] for s in plan.segments], want["segments"])
                    self.assertEqual(plan.left_out, want["left_out"])
                    self.assertEqual(plan.mode, want["mode"])

    def test_library_default_is_still_v54(self):
        sc = scenarios()[0]
        f, mats = sc["footage"], sc["footage"].materials()
        _, plan = plan_edl("t", mats, {m.source: Res(m.source) for m in mats}, "auto", sc["secs"], CFG, {}, "use", probe=f.probe, seed=1)
        self.assertEqual(plan.stats.get("strategy"), "v54")
        self.assertEqual([[s.source, s.in_frame, s.out_frame] for s in plan.segments], BASE[sc["name"]]["auto_v54_seed1"]["segments"])

    def test_one_block_ignores_strategy(self):
        sc = scenarios()[0]
        mats = sc["footage"].materials()
        a = plan_edl("t", mats, {m.source: Res(m.source) for m in mats}, "block", None, CFG, strategy="v54")[1]
        b = plan_edl("t", mats, {m.source: Res(m.source) for m in mats}, "block", None, CFG, strategy="scored")[1]
        self.assertEqual(snap(a), snap(b))
        self.assertEqual(snap(a), BASE[sc["name"]]["one_block"])

    def test_bad_strategy_is_refused(self):
        sc = scenarios()[0]
        mats = sc["footage"].materials()
        with self.assertRaises(PlanError):
            plan_edl("t", mats, {m.source: Res(m.source) for m in mats}, "auto", 10, CFG, strategy="random")


class ScoredAutoShots(unittest.TestCase):
    def test_same_footage_same_cut_every_time_and_no_seed(self):
        for sc in scenarios():
            with self.subTest(sc["name"]):
                runs = [snap(scored(sc)) for _ in range(3)]
                self.assertEqual(runs[0], runs[1])
                self.assertEqual(runs[1], runs[2])

    def test_length_matches_the_request_where_the_footage_allows(self):
        for sc in scenarios():
            if sc["name"].startswith("08"):
                continue
            with self.subTest(sc["name"]):
                p = scored(sc)
                self.assertAlmostEqual(secs(p), sc["secs"], delta=1.01, msg=f"{secs(p)} vs {sc['secs']}")

    def test_insufficient_footage_uses_everything_and_says_so(self):
        sc = [s for s in scenarios() if s["name"].startswith("08")][0]
        p = scored(sc)
        self.assertEqual(p.mode, "FULL")
        self.assertLess(secs(p), sc["secs"])
        self.assertEqual(sum(1 for d in p.decisions if d["decision"] == "selected"), 3)

    def test_never_the_same_footage_twice(self):
        for sc in scenarios():
            with self.subTest(sc["name"]):
                segs = [(s.source, s.in_frame, s.out_frame) for s in scored(sc).segments]
                for i, a in enumerate(segs):
                    for b in segs[i + 1:]:
                        self.assertFalse(a[0] == b[0] and a[1] < b[2] and b[1] < a[2], (a, b))

    def test_every_piece_has_a_reason_from_real_numbers(self):
        for sc in scenarios():
            with self.subTest(sc["name"]):
                p = scored(sc)
                for d in p.decisions:
                    if d["decision"] == "selected":
                        self.assertTrue(d["reasons"])
                        self.assertTrue(all(r.startswith("Selected – ") for r in d["reasons"]))
                        if d["case"] != "protected":
                            sc_ = d["scores"]
                            self.assertEqual(set(sc_), {"quality", "uniqueness", "continuity", "duration", "relevance", "repetition_penalty", "total"})
                            self.assertIsNone(sc_["relevance"])                     # relevance is never invented
                    else:
                        self.assertTrue(d["why"].startswith("Rejected – "))
                        self.assertNotIn("relevance", d["why"])

    def test_weights_add_up_and_none_dominates(self):
        ec = EditorialConfig()
        self.assertAlmostEqual(ec.weights_sum(), 1.0)
        self.assertLessEqual(max(ec.w_quality, ec.w_unique, ec.w_continuity, ec.w_duration), 0.35)

    def test_near_duplicates_are_rejected_with_the_distance(self):
        sc = [s for s in scenarios() if s["name"].startswith("02")][0]
        p = scored(sc)
        dups = [d for d in p.decisions if d["decision"] == "rejected" and d.get("code") == "duplicate"]
        self.assertEqual(len(dups), 2)
        self.assertTrue(all("fingerprint bits" in d["why"] for d in dups))

    def test_a_clearly_better_duplicate_replaces_the_first(self):
        f = Footage({"a": [shot(8, sig("z"), luma=15, sharp=1.0), shot(8, near(sig("z"), 2)), shot(8, sig("y")), shot(8, sig("w"))]})
        p = plan_auto_shots_scored(f.materials(), 12, CFG, "use", {}, f.probe, f.motion)
        rejected = [d for d in p.decisions if d["decision"] == "rejected"]
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0]["from_s"], 0.0)                                # the dark first one went, the good second one stayed
        self.assertTrue(any(d["decision"] == "selected" and d["shot_from_s"] == 8.0 for d in p.decisions))

    def test_poor_pictures_are_only_used_when_needed(self):
        sc = [s for s in scenarios() if s["name"].startswith("03 ")][0]               # quality 'use': flagged shots stay allowed
        p = scored(sc)
        chosen = {d["shot_from_s"] for d in p.decisions if d["decision"] == "selected"}
        poor_starts = {8.0, 16.0, 24.0}                                                # dark, blurred, blown out
        self.assertFalse(chosen & poor_starts, "good alternatives existed, so the poor shots should not be needed")

    def test_poor_picture_is_used_and_explained_when_no_alternative_exists(self):
        f = Footage({"a": [shot(8, sig("g1")), shot(8, sig("g2"), luma=10), shot(8, sig("g3"), sharp=0.5)]})
        p = plan_auto_shots_scored(f.materials(), 24, CFG, "skip", {}, f.probe, f.motion)
        self.assertGreaterEqual(secs(p), 20.9)                                         # 'skip' still gives the footage: flagged shots come back (whole seconds, as V5.4)
        flagged = [d for d in p.decisions if d["decision"] == "selected" and d.get("flagged")]
        self.assertEqual(len(flagged), 2)
        self.assertTrue(all("picture flagged" in " ".join(d["reasons"]) for d in flagged))

    def test_protected_footage_is_never_dropped_for_quality(self):
        sc = [s for s in scenarios() if s["name"].startswith("07")][0]
        p = scored(sc)
        prot = [d for d in p.decisions if d.get("case") == "protected"]
        self.assertEqual(len(prot), 1)
        self.assertTrue(any(s.source == "a" and s.in_frame <= 8 * 25 and s.out_frame >= 16 * 25 for s in p.segments))

    def test_static_footage_is_not_allowed_to_linger(self):
        f = Footage({"a": [shot(40, sig("s1"), motion=0.1)] + [shot(10, sig(f"m{i}"), motion=6) for i in range(4)]})
        p = plan_auto_shots_scored(f.materials(), 40, CFG, "use", {}, f.probe, f.motion)
        longest_static = max(d["seconds"] for d in p.decisions if d["decision"] == "selected" and d["shot_from_s"] == 0.0)
        self.assertLessEqual(longest_static, 8)
        self.assertAlmostEqual(secs(p), 40, delta=1.01)

    def test_moving_footage_gets_the_longer_length_still_gets_the_shorter(self):
        f = Footage({"a": [shot(30, sig(f"v{i}"), motion=(0.1 if i % 2 else 7.0)) for i in range(8)]})
        p = plan_auto_shots_scored(f.materials(), 30, CFG, "use", {}, f.probe, f.motion)
        still = [d["seconds"] for d in p.decisions if d["decision"] == "selected" and d["measurements"].get("motion", 9) < 0.8]
        moving = [d["seconds"] for d in p.decisions if d["decision"] == "selected" and d["measurements"].get("motion", 0) >= 4]
        self.assertTrue(still and moving)
        self.assertLessEqual(max(still), CFG.shot_min + 1)
        self.assertGreaterEqual(max(moving), max(still))

    def test_adjacent_pieces_are_not_look_alikes_when_alternatives_exist(self):
        sc = [s for s in scenarios() if s["name"].startswith("01")][0]
        p = scored(sc)
        sel = [d for d in p.decisions if d["decision"] == "selected"]
        self.assertGreater(len({d["source"] for d in sel}), 1)
        self.assertGreater(len({(d["source"], d["shot_from_s"]) for d in sel}), 2)

    def test_unmeasurable_pictures_do_not_crash_or_get_invented_reasons(self):
        f = Footage({"a": [shot(8, None, luma=None, sharp=None, motion=None) for _ in range(6)]})
        p = plan_auto_shots_scored(f.materials(), 12, CFG, "use", {}, lambda m, s, e: (None, None, None), lambda m, s, e: None)
        self.assertTrue(p.segments)
        for d in p.decisions:
            if d["decision"] == "selected":
                self.assertFalse(any("high picture quality" in r or "unique" in r for r in d["reasons"]), d["reasons"])

    def test_probe_failure_falls_back_to_v54_with_a_note(self):
        sc = scenarios()[0]
        f, mats = sc["footage"], sc["footage"].materials()
        import newsedit_core.editorial as ed
        real = ed.plan_auto_shots_scored
        ed.plan_auto_shots_scored = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            _, plan = plan_edl("t", mats, {m.source: Res(m.source) for m in mats}, "auto", sc["secs"], CFG, {}, "use", probe=f.probe, seed=1, strategy="scored")
        finally:
            ed.plan_auto_shots_scored = real
        self.assertEqual(plan.stats["strategy"], "v54")
        self.assertIn("boom", plan.stats["strategy_fallback"])
        self.assertEqual([[s.source, s.in_frame, s.out_frame] for s in plan.segments], BASE[sc["name"]]["auto_v54_seed1"]["segments"])

    def test_filters_switched_off_in_settings_are_respected(self):
        sc = [s for s in scenarios() if s["name"].startswith("02")][0]
        f = sc["footage"]
        p = plan_auto_shots_scored(f.materials(), sc["secs"], CutConfig(dup_filter=False, quality_filter=False), "use", {}, f.probe, f.motion)
        self.assertFalse([d for d in p.decisions if d.get("code") == "duplicate"])
        self.assertEqual(p.stats["dup"], 0)


class StoryRelevance(unittest.TestCase):
    """V6 relevance: story text against text the editor supplied. Never a file name, never invented."""

    def footage(self):
        return Footage({"harbour": [shot(10, sig(f"h{i}")) for i in range(2)], "market": [shot(10, sig(f"m{i}")) for i in range(2)],
                        "office": [shot(10, sig(f"o{i}")) for i in range(2)], "street": [shot(10, sig(f"s{i}")) for i in range(2)]})

    def run_plan(self, f, rel, secs=12):
        return plan_auto_shots_scored(f.materials(), secs, CFG, "use", {}, f.probe, f.motion, relevance=rel)

    def test_no_story_text_means_not_assessed_and_the_same_cut(self):
        f = self.footage()
        a, b = self.run_plan(f, None), self.run_plan(f, Relevance("", {"harbour": "fire"}))
        self.assertEqual(snap(a)["segments"], snap(b)["segments"])
        self.assertTrue(a.stats["relevance"].startswith("not assessed"))
        self.assertTrue(all(d["scores"]["relevance"] is None for d in a.decisions if d["decision"] == "selected"))

    def test_a_file_name_is_never_evidence(self):
        f = self.footage()
        with_story = self.run_plan(f, Relevance("harbour fire", {}))
        without = self.run_plan(f, None)
        self.assertEqual(snap(with_story)["segments"], snap(without)["segments"])
        self.assertIn("file names are not used", with_story.stats["relevance"])

    def test_clip_notes_matching_the_story_are_preferred_and_explained(self):
        f = self.footage()
        rel = Relevance("Fire at the harbour warehouse, firefighters", {"harbour": "fire at the harbour warehouse with firefighters", "market": "fish market crowd"})
        p = self.run_plan(f, rel)
        sel = [d for d in p.decisions if d["decision"] == "selected"]
        harbour = [d for d in sel if d["source"] == "harbour"]
        self.assertEqual(len(harbour), 2)                                      # both harbour shots are in the cut
        self.assertTrue(all(any("supports the story" in r and "clip note" in r for r in d["reasons"]) for d in harbour))
        self.assertTrue(all(d["scores"]["relevance"] == 1.0 for d in harbour))
        self.assertTrue(all(d["scores"]["relevance"] is None for d in sel if d["source"] in ("office", "street")))   # no evidence: unknown
        market = [d for d in p.decisions if d["decision"] == "rejected" and d["source"] == "market"]
        self.assertTrue(market and all("no story terms in its clip note" in d["why"] for d in market))   # evidence, no match: said so
        self.assertIn("assessed from 4 of 8 shots", p.stats["relevance"])

    def test_relevance_is_deterministic(self):
        f = self.footage()
        rel = Relevance("harbour fire", {"harbour": "fire at the harbour"})
        self.assertEqual(snap(self.run_plan(f, rel)), snap(self.run_plan(f, rel)))

    def test_relevant_footage_of_lower_quality_is_not_thrown_away_for_picture_quality(self):
        f = Footage({"story": [shot(10, sig("dim"), luma=48, sharp=5.0)], "other": [shot(10, sig(f"x{i}")) for i in range(6)]})
        rel = Relevance("the mayor speaks", {"story": "the mayor speaks at the podium"})
        without = self.run_plan(f, None, 12)
        with_rel = self.run_plan(f, rel, 12)
        self.assertNotIn("story", {d["source"] for d in without.decisions if d["decision"] == "selected"})
        self.assertIn("story", {d["source"] for d in with_rel.decisions if d["decision"] == "selected"})

    def test_relevance_never_drops_protected_footage_or_changes_the_length(self):
        f = self.footage()
        rel = Relevance("harbour fire", {"harbour": "fire at the harbour"})
        p = plan_auto_shots_scored(f.materials(), 20, CFG, "use", {"market": [(0, 100)]}, f.probe, f.motion, relevance=rel)
        self.assertTrue(any(s.source == "market" and s.in_frame == 0 for s in p.segments))
        self.assertAlmostEqual(secs(p), 20, delta=1.01)

    def test_a_transcript_provider_can_supply_per_shot_evidence(self):
        f = self.footage()
        spoken = {("office", 0.0): "the council approved the new flood barrier"}
        rel = Relevance("flood barrier council", {}, evidence=lambda m, s, e: spoken.get((m.source, round(s, 1)), ""))
        p = self.run_plan(f, rel, 8)
        hit = [d for d in p.decisions if d["decision"] == "selected" and d["source"] == "office" and d["shot_from_s"] == 0.0]
        self.assertTrue(hit and any("speech in the shot" in r for r in hit[0]["reasons"]))

    def test_a_failing_provider_is_not_an_error(self):
        f = self.footage()
        def boom(m, s, e):
            raise RuntimeError("no transcript")
        p = self.run_plan(f, Relevance("harbour", {}, evidence=boom))
        self.assertTrue(p.segments)
        self.assertTrue(p.stats["relevance"].startswith("not assessed"))

    def test_story_order_ignores_relevance_completely(self):
        sc = scenarios()[3]
        f, mats = sc["footage"], sc["footage"].materials()
        a = plan_edl("t", mats, {m.source: Res(m.source) for m in mats}, "story_order", sc["secs"], CFG, {}, probe=f.probe, motion_probe=f.motion)[1]
        b = plan_edl("t", mats, {m.source: Res(m.source) for m in mats}, "story_order", sc["secs"], CFG, {}, probe=f.probe, motion_probe=f.motion,
                     relevance=Relevance("harbour", {"harbour": "harbour"}))[1]
        self.assertEqual(snap(a)["segments"], snap(b)["segments"])
        self.assertEqual(snap(a)["segments"], BASE[sc["name"]]["story_order"]["segments"])

    def test_tokens_and_notes(self):
        self.assertEqual(tokens("The Fires at the harbour, 2026!"), {"fire", "harbour"})
        self.assertIn("harbour", tokens("हार्बर harbour"))
        ids = {"/x/harbour1.mp4": "id1"}
        self.assertEqual(notes_from_items(["harbour1=flames", "harbour1.mp4=smoke"], ids), {"id1": "flames smoke"})
        with self.assertRaises(PlanError):
            notes_from_items(["nope=flames"], ids)
        with self.assertRaises(PlanError):
            notes_from_items(["harbour1="], ids)


class RelevanceThroughTheApp(unittest.TestCase):
    """The same inputs through the web request and the job queue (real video, real job runner)."""

    def test_job_with_story_text_and_notes_is_planned_rendered_and_delivered(self):
        import tempfile
        from tests.test_stage11b import Jobs
        from tests.test_autocut import make_shots
        j = Jobs()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_shots(root / "harbour.mp4")
            make_shots(root / "market.mp4", ("testsrc", "rgbtestsrc"), 10)
            job = j.run_job(root, "autocut", {"clips": [str(root / "harbour.mp4"), str(root / "market.mp4")], "mode": "auto", "dur": 12,
                                              "story_text": "fire at the harbour", "clip_notes": ["harbour=fire at the harbour warehouse"],
                                              **j.common(root)})
            self.assertEqual(job["state"], "done", job["error"])

    def test_a_note_for_an_unknown_clip_fails_the_job_with_a_clear_message(self):
        import tempfile
        from tests.test_stage11b import Jobs
        from tests.test_autocut import make_shots
        j = Jobs()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            make_shots(root / "harbour.mp4", seconds=4)
            job = j.run_job(root, "autocut", {"clips": [str(root / "harbour.mp4")], "mode": "auto", "dur": 3, "story_text": "fire",
                                              "clip_notes": ["nope=fire"], **j.common(root)})
            self.assertEqual(job["state"], "failed")
            self.assertIn("clip notes look like", job["error"])


from tests import test_web as tw  # noqa: E402


class WebRelevance(tw.Env):
    def setUp(self):
        super().setUp()
        self.c.login("ed@news.test", "secret-pw")
        self.a, self.b = self.clip("a.mp4"), self.clip("b.mp4")

    def post(self, **kw):
        return self.c.req("POST", "/api/auto", kw)

    def test_story_text_and_notes_are_queued(self):
        st, js, _ = self.post(mode="auto", clips=[self.a, self.b], dur="1:00", strategy="scored", story_text="Fire at the harbour",
                              clip_notes="a = fire at the harbour\nb=crowd", name="Fire")
        self.assertEqual(st, 201, js)
        p = self.app.store.get(js["id"])["payload"]
        self.assertEqual((p["story_text"], p["strategy"]), ("Fire at the harbour", "scored"))
        self.assertEqual(p["clip_notes"], ["a = fire at the harbour", "b=crowd"])

    def test_a_note_for_a_clip_that_is_not_in_the_cut_is_refused(self):
        st, js, _ = self.post(mode="auto", clips=[self.a], dur="1:00", story_text="Fire", clip_notes="zzz=fire", name="Fire")
        self.assertEqual(st, 400)

    def test_bad_strategy_and_oversized_text_are_refused(self):
        self.assertEqual(self.post(mode="auto", clips=[self.a], dur="1:00", strategy="random", name="x")[0], 400)
        self.assertEqual(self.post(mode="auto", clips=[self.a], dur="1:00", story_text="x" * 4001, name="x")[0], 400)

    def test_default_strategy_is_scored_and_story_is_optional(self):
        st, js, _ = self.post(mode="auto", clips=[self.a], dur="1:00", name="Plain")
        self.assertEqual(st, 201)
        p = self.app.store.get(js["id"])["payload"]
        self.assertEqual((p["strategy"], p["story_text"], p["clip_notes"]), ("scored", "", []))


class StoryOrderReview(unittest.TestCase):
    def _review(self, sc):
        f, mats = sc["footage"], sc["footage"].materials()
        plan = plan_story_order(mats, sc["secs"], CFG, sc["keeps"])
        before = copy.deepcopy(snap(plan))
        review_story_order(plan, mats, CFG, sc["keeps"], f.probe, f.motion)
        return plan, before

    def test_review_never_changes_the_plan(self):
        for sc in scenarios():
            with self.subTest(sc["name"]):
                plan, before = self._review(sc)
                after = snap(plan)
                after["stats"] = {k: v for k, v in after["stats"].items() if k != "review"}
                self.assertEqual(after, before)

    def test_chronological_order_is_kept(self):
        for sc in scenarios():
            with self.subTest(sc["name"]):
                plan, _ = self._review(sc)
                order = {m.source: i for i, m in enumerate(sc["footage"].materials())}
                keys = [(order[s.source], s.in_frame) for s in plan.segments]
                self.assertEqual(keys, sorted(keys))

    def test_all_five_warning_types_can_be_raised(self):
        f = Footage({"a": [shot(10, sig("w1"), luma=120, motion=3), shot(10, near(sig("w1"), 3), luma=122, motion=3),       # repeated
                           shot(10, sig("w3"), luma=12, sharp=8, motion=3),                                                 # low quality + abrupt
                           shot(2, sig("w4")),                                                                              # short, not used
                           shot(12, sig("w5"), luma=200, motion=0.1)]})                                                     # long static
        mats = f.materials()
        plan = plan_story_order(mats, 40, CFG, {})
        review_story_order(plan, mats, CFG, {}, f.probe, f.motion)
        kinds = {w["type"] for w in plan.warnings}
        self.assertEqual(kinds, {"repeated_similar", "low_quality", "abrupt_transition", "short_shot", "long_static"})
        self.assertTrue(all(w["message"].startswith("Warning – ") for w in plan.warnings))

    def test_shortened_and_excluded_footage_is_recorded_with_the_reason(self):
        sc = [s for s in scenarios() if s["name"].startswith("09")][0]
        plan, _ = self._review(sc)
        kinds = {d["decision"] for d in plan.decisions}
        self.assertIn("shortened", kinds)
        self.assertIn("excluded", kinds)
        self.assertTrue(all(d["reason"] for d in plan.decisions))

    def test_low_quality_footage_is_warned_not_removed(self):
        sc = [s for s in scenarios() if s["name"].startswith("10")][0]
        plan, _ = self._review(sc)
        self.assertTrue([w for w in plan.warnings if w["type"] == "low_quality"])
        self.assertEqual(plan.mode, "ORDER")

    def test_unmeasured_motion_gives_no_static_warning(self):
        f = Footage({"a": [shot(20, sig("q1"), motion=None), shot(20, sig("q2"), motion=None)]})
        mats = f.materials()
        plan = plan_story_order(mats, 30, CFG, {})
        review_story_order(plan, mats, CFG, {}, f.probe, f.motion)
        self.assertFalse([w for w in plan.warnings if w["type"] == "long_static"])

    def test_a_failing_review_does_not_stop_the_plan(self):
        sc = scenarios()[0]
        mats = sc["footage"].materials()
        def bad(*a, **k):
            raise RuntimeError("probe died")
        edl, plan = plan_edl("t", mats, {m.source: Res(m.source) for m in mats}, "story_order", sc["secs"], CFG, {}, probe=bad, motion_probe=bad)
        self.assertEqual([[s.source, s.in_frame, s.out_frame] for s in plan.segments], BASE[sc["name"]]["story_order"]["segments"])


class Audit(unittest.TestCase):
    def test_the_audit_log_uses_the_real_reasons_not_the_old_shuffle_text(self):
        from newsedit_core.cutaudit import audit_cut
        sc = scenarios()[0]
        f, mats = sc["footage"], sc["footage"].materials()
        plan = plan_auto_shots_scored(mats, sc["secs"], CFG, "use", {}, f.probe, f.motion)
        log, checks, notes = audit_cut(mats, plan.segments, mode="auto", plan_mode=plan.mode, cfg=CFG, requested_seconds=sc["secs"], keeps={},
                                       left_out=plan.left_out, probe=f.probe, decisions=plan.decisions)
        self.assertTrue(log)
        self.assertTrue(all("seeded random" not in e["reason"] for e in log))
        self.assertTrue(all(e["reason"].startswith("Selected – ") for e in log))

    def test_without_decisions_the_audit_text_is_unchanged(self):
        from newsedit_core.cutaudit import audit_cut
        sc = scenarios()[0]
        f, mats = sc["footage"], sc["footage"].materials()
        plan = plan_auto_shots(mats, sc["secs"], CFG, "use", {}, f.probe, 1)
        log, _, _ = audit_cut(mats, plan.segments, mode="auto", plan_mode=plan.mode, cfg=CFG, requested_seconds=sc["secs"], keeps={}, left_out=plan.left_out, probe=f.probe)
        self.assertTrue(all("seeded random" in e["reason"] for e in log))


class RealVideo(unittest.TestCase):
    """Real ffmpeg video through conform, scene detection, the real picture and motion probes and a render."""

    @classmethod
    def setUpClass(cls):
        import tempfile
        from newsedit_core.autocut import load_materials
        from tests.compare_v54_v6 import make_real
        cls._t = tempfile.TemporaryDirectory()
        cls.root = Path(cls._t.name)
        freeze = "select='eq(n,12)',loop=loop=199:size=1,setpts=N/(25*TB)"
        make_real(cls.root / "a.mp4", [("testsrc2", ""), ("mandelbrot", freeze), ("testsrc2", "eq=brightness=-0.85"), ("testsrc2", "gblur=sigma=14"),
                                        ("life=ratio=0.2:death_color=#00aa00:life_color=#ffffff", "")])
        make_real(cls.root / "b.mp4", [("testsrc2", ""), ("mandelbrot", ""), ("cellauto", "")])
        cls.results, cls.mats, cls.ids = load_materials([cls.root / "a.mp4", cls.root / "b.mp4"], cls.root / "cache")

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def plan(self, mode, secs, **kw):
        return plan_edl("t", self.mats, self.results, mode, secs, CFG, {}, "use", strategy="scored", **kw)

    def test_scored_cut_is_repeatable_on_real_video_and_has_the_right_length(self):
        e1, p1 = self.plan("auto", 20)
        e2, p2 = self.plan("auto", 20)
        self.assertEqual(e1.to_dict()["segments"], e2.to_dict()["segments"])
        self.assertNotIn("strategy_fallback", p1.stats)
        self.assertEqual(p1.stats["strategy"], "scored")
        self.assertEqual(e1.total_frames, 20 * 25)
        self.assertGreater(p1.stats["motion_measured"], 0)

    def test_the_dark_shot_is_not_chosen_when_good_footage_exists(self):
        _, p = self.plan("auto", 15)                                                    # enough footage to choose from
        self.assertEqual(p.stats["case"], "PLENTY")
        chosen = {(d["source"], d["shot_from_s"]) for d in p.decisions if d["decision"] == "selected"}
        self.assertNotIn(("a", 16.0), chosen)                                           # the dark shot
        why = [d["why"] for d in p.decisions if d["decision"] == "rejected" and (d["source"], d["from_s"]) == ("a", 16.0)]
        self.assertTrue(why and why[0].startswith("Rejected – not needed"), why)

    def test_with_limited_footage_the_dark_shot_is_used_and_the_reason_says_so(self):
        _, p = self.plan("auto", 20)
        dark = [d for d in p.decisions if d["decision"] == "selected" and (d["source"], d["shot_from_s"]) == ("a", 16.0)]
        self.assertTrue(dark and "flagged too dark" in " ".join(dark[0]["reasons"]), dark)

    def test_the_scored_plan_renders_to_the_planned_length(self):
        import subprocess
        from newsedit_core.render import render
        edl, _ = self.plan("auto", 20)
        out = self.root / "scored.mp4"
        render(edl, self.root / "cache", out)
        dur = float(json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(out)],
                                              capture_output=True, text=True).stdout)["format"]["duration"])
        self.assertAlmostEqual(dur, 20.0, delta=0.1)

    def test_story_order_on_real_video_warns_about_the_dark_shot_and_keeps_the_order(self):
        base = plan_story_order(self.mats, 30, CFG, {})
        edl, p = self.plan("story_order", 30)
        self.assertEqual([[s.source, s.in_frame, s.out_frame] for s in p.segments], [[s.source, s.in_frame, s.out_frame] for s in base.segments])
        kinds = {w["type"] for w in p.warnings}
        self.assertIn("low_quality", kinds)
        self.assertIn("abrupt_transition", kinds)


if __name__ == "__main__":
    unittest.main()
