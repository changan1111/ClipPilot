"""V7.3: which shots editors replace, why, and in what context (replace.py)."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np

from newsedit_core import learn, replace
from newsedit_core.autocut import CutConfig
from newsedit_core.editorial import EditorialConfig, config_with, plan_auto_shots_scored
from tests.scenarios import Footage, shot, sig


def sh(pic, length=3.0, size=None, motion=0.0, sharp=10.0, luma=120.0, faces=None, i=0, s=0.0):
    """A measured shot of a finished video. Different `pic` are unrelated pictures (about 32 bits apart)."""
    return {"i": i, "s": s, "e": s + length, "len": length, "sig": sig(pic), "luma": luma, "sharp": sharp, "motion": motion,
            "faces": faces, "size": size}


def clock(shots):
    t = 0.0
    for n, x in enumerate(shots):
        x["i"], x["s"], x["e"], t = n, t, t + x["len"], t + x["len"]
    return {"duration": t, "shots": shots}


class Align(unittest.TestCase):
    def test_a_replaced_shot(self):
        K = [sh("a"), sh("b"), sh("c"), sh("d")]
        F = [sh("a"), sh("x"), sh("c"), sh("d")]
        al = replace.align(K, F)
        self.assertEqual([(a, b) for a, b, _ in al["kept"]], [(0, 0), (2, 2), (3, 3)])
        self.assertEqual(al["replaced"], [(1, 1)])
        self.assertEqual((al["removed"], al["inserted"], al["moved"]), ([], [], []))

    def test_removed_and_inserted(self):
        al = replace.align([sh("a"), sh("b"), sh("c")], [sh("a"), sh("c")])
        self.assertEqual((al["removed"], al["replaced"], al["inserted"]), ([1], [], []))
        al = replace.align([sh("a"), sh("c")], [sh("a"), sh("y"), sh("c")])
        self.assertEqual((al["removed"], al["replaced"], al["inserted"]), ([], [], [1]))

    def test_a_moved_shot_is_not_a_replacement(self):
        al = replace.align([sh("a"), sh("b"), sh("c")], [sh("b"), sh("c"), sh("a")])
        self.assertEqual([m[0] for m in al["moved"]], [0])
        self.assertEqual((al["replaced"], al["removed"], al["inserted"]), ([], [], []))

    def test_two_dropped_one_new_is_one_replacement_and_one_removal(self):
        al = replace.align([sh("a"), sh("b"), sh("c"), sh("d")], [sh("a"), sh("x"), sh("d")])
        self.assertEqual(al["replaced"], [(1, 1)])
        self.assertEqual(al["removed"], [2])

    def test_the_same_picture_re_encoded_is_still_the_same_shot(self):
        a, b = sh("a"), sh("a")
        b["sig"] ^= 0b10110                                   # 3 bits of compression noise
        self.assertEqual(replace.same_shot(a, b), 3)

    def test_flat_pictures_need_the_same_brightness(self):
        a, b = sh("a", luma=20), sh("a", luma=200)            # same fingerprint (e.g. two flat colours), clearly different pictures
        self.assertIsNone(replace.same_shot(a, b))

    def test_unmeasured_shots_never_match(self):
        a = sh("a")
        a["sig"] = None
        self.assertIsNone(replace.same_shot(a, sh("a")))


class Why(unittest.TestCase):
    def pair(self, k, p, K=None):
        K = K or [k]
        i = K.index(k)
        kt = replace.traits(K, i, replace._median([x["sharp"] for x in K if x.get("sharp") is not None]))
        return {w["code"] for w in replace.explain(k, p, kt, replace.bits_apart(k["sig"], p["sig"]), None)}, kt

    def test_the_same_size_in_a_row(self):
        K = [sh("a", size="wide"), sh("b", size="wide"), sh("c", size="medium")]
        codes, kt = self.pair(K[1], sh("x", size="close"), K)
        self.assertTrue(kt["repeats_size"])
        self.assertIn("same_size_in_a_row", codes)

    def test_a_still_picture_for_one_with_movement(self):
        codes, _ = self.pair(sh("a", motion=0.1), sh("x", motion=5.0))
        self.assertIn("still_for_movement", codes)

    def test_a_dark_picture_for_a_good_one_and_a_soft_one_for_a_sharp_one(self):
        codes, _ = self.pair(sh("a", luma=20, sharp=4), sh("x", luma=120, sharp=9))
        self.assertTrue({"better_exposure", "sharper"} <= codes)

    def test_a_person_added_and_a_cutaway(self):
        self.assertIn("person_added", self.pair(sh("a", faces=0), sh("x", faces=1))[0])
        self.assertIn("person_removed", self.pair(sh("a", faces=1), sh("x", faces=0))[0])

    def test_a_reason_is_only_given_for_a_measured_difference(self):
        codes, _ = self.pair(sh("a"), sh("x"))
        self.assertEqual(codes, {"no_measured_reason"})
        k = sh("a")                                              # nothing measured at all
        k.update(luma=None, sharp=None, motion=None)
        p = sh("x")
        p.update(luma=None, sharp=None, motion=None)
        self.assertEqual(self.pair(k, p)[0], {"no_measured_reason"})

    def test_same_scene_other_moment(self):
        k, p = sh("a"), sh("a")
        p["sig"] ^= 0b111111111111111                            # 15 bits: not the same shot, but the same scene
        self.assertIn("same_scene_other_moment", self.pair(k, p)[0])


class Pair(unittest.TestCase):
    def test_counts_context_and_reliability(self):
        K = clock([sh("a", 3, "wide"), sh("b", 3, "wide"), sh("c", 3, "medium"), sh("d", 3, "close"), sh("e", 3)])
        F = clock([sh("a", 3, "wide"), sh("x", 3, "close"), sh("c", 6, "medium"), sh("d", 3, "close"), sh("e", 3)])
        r = replace.analyse_pair(K, F, "news_package", "ravi")
        self.assertEqual(r["counts"], {"kept": 3, "retimed": 1, "moved": 0, "replaced": 1, "removed": 0, "inserted": 0})
        self.assertTrue(r["reliable"])
        e = r["events"][0]
        self.assertEqual((e["pos"], e["context"]["position"], e["size_move"]), (1, "body", "wide>close"))
        self.assertEqual((e["context"]["prev_size"], e["context"]["next_size"]), ("wide", "medium"))
        self.assertEqual(e["context"]["editor"], "ravi")
        self.assertIn("same_size_in_a_row", [w["code"] for w in e["why"]])
        self.assertEqual([s["status"] for s in r["shots"]], ["kept", "replaced", "retimed", "kept", "kept"])

    def test_the_first_and_last_shot_are_openers_and_closers(self):
        K = clock([sh("a"), sh("b"), sh("c")])
        F = clock([sh("x"), sh("b"), sh("y")])
        r = replace.analyse_pair(K, F)
        self.assertEqual([e["context"]["position"] for e in r["events"]], ["opener", "closer"])

    def test_a_complete_re_cut_is_not_counted(self):
        K = clock([sh(f"k{i}") for i in range(6)])
        F = clock([sh(f"f{i}") for i in range(6)])
        r = replace.analyse_pair(K, F)
        self.assertFalse(r["reliable"])
        self.assertEqual(r["match_share"], 0.0)
        p = replace.build_replacements([{"schema": 1, "name": "x.mp4", "story": "s", **r}])
        self.assertEqual((p["pairs"], p["reliable_pairs"], p["all"]), (1, 0, None))
        self.assertTrue(p["notes"])

    def test_the_plan_reason_travels_with_the_cut(self):
        K = clock([sh("a", 3), sh("b", 3)])["shots"]
        replace._attach_plan(K, {"pieces": [{"seconds": 3}, {"seconds": 3}],
                                 "items": [{"piece": 1, "reason": "Selected - unique footage", "confidence": 0.9},
                                           {"piece": 2, "reason": "Selected - needed to maintain duration", "confidence": 0.4, "review": True}]})
        self.assertEqual(K[1]["clippilot_reason"], "Selected - needed to maintain duration")
        self.assertTrue(K[1]["clippilot_review"])
        with tempfile.TemporaryDirectory() as d:
            cut = Path(d) / "story.mp4"
            replace.write_plan_sidecar({"pieces": [{"seconds": 3}], "items": [{"piece": 1, "reason": "r"}], "mode": "auto", "decisions": ["ignored"]}, replace.plan_sidecar_path(cut))
            self.assertEqual(replace.read_plan_sidecar(cut)["items"][0]["reason"], "r")
            self.assertNotIn("decisions", replace.read_plan_sidecar(cut))
            self.assertIsNone(replace.read_plan_sidecar(Path(d) / "other.mp4"))


def stories(n, still_replaced=True, per=4):
    """n stories; in each, `per` shots are replaced and 6 are kept. Replaced shots are still pictures (when still_replaced); kept ones move."""
    recs = []
    for s in range(n):
        shots, events = [], []
        for i in range(per + 6):
            rep = i < per
            shots.append({"pos": i, "of": per + 6, "status": "replaced" if rep else "kept", "len": 3.0, "size": "wide", "motion": 0.1 if rep == still_replaced else 5.0,
                          "position": "body", "traits": {"still": rep == still_replaced, "repeats_size": False, "has_face": None}})
            if rep:
                events.append({"pos": i, "of": per + 6, "story": "x", "dropped": {}, "replacement": {}, "size_move": "wide>close", "bits_apart": 30,
                               "why": [{"code": "still_for_movement", "text": ""}], "context": {"position": "body"}})
        recs.append({"schema": 1, "name": f"s{s}.mp4", "story": "news", "reliable": True, "counts": {"inserted": 0}, "shots": shots, "events": events})
    return recs


class Habits(unittest.TestCase):
    def test_a_trait_replaced_shots_have_much_more_often_is_a_habit(self):
        g = replace.build_replacements(stories(12))["all"]
        c = g["contrast"]["still"]
        self.assertEqual((c["replaced_share"], c["kept_share"], c["habit"]), (1.0, 0.0, True))
        self.assertEqual((g["counts"]["replaced"], g["reasons"], g["size_moves"]), (48, {"still_for_movement": 48}, {"wide>close": 48}))
        self.assertTrue(any("a still picture" in h for h in g["habits"]))

    def test_too_few_stories_or_replacements_is_no_habit(self):
        self.assertFalse(replace.build_replacements(stories(9))["all"]["contrast"]["still"]["habit"])     # 36 replacements, 9 stories
        self.assertFalse(replace.build_replacements(stories(12, per=2))["all"]["contrast"]["still"]["habit"])   # 24 replacements

    def test_a_trait_kept_shots_have_just_as_often_is_no_habit(self):
        recs = stories(12)
        for r in recs:
            for s in r["shots"]:
                s["traits"]["still"] = True                     # everything is still: the trait says nothing
        self.assertFalse(replace.build_replacements(recs)["all"]["contrast"]["still"]["habit"])

    def test_clippilot_reasons_are_counted_per_reason(self):
        recs = stories(12)
        for r in recs:
            for s in r["shots"]:
                s["clippilot_reason"] = "Selected - still footage kept short (3 s)" if s["status"] == "replaced" else "Selected - high picture quality"
        kr = replace.build_replacements(recs)["all"]["clippilot_reasons"]
        self.assertEqual(kr["Selected - still footage kept short (# s)"]["rate"], 1.0)
        self.assertEqual(kr["Selected - high picture quality"]["rate"], 0.0)

    def test_the_report_names_the_habit_and_says_the_reasons_are_inferred(self):
        md = replace.render_markdown(replace.build_replacements(stories(12)))
        self.assertIn("HABIT", md)
        self.assertIn("inferred", md)
        self.assertIn("wide to close 48", md)


class Applying(unittest.TestCase):
    def test_only_a_habit_sets_a_number_and_it_stays_inside_its_bounds(self):
        a = replace.applied_editorial(stories(12))
        self.assertEqual(a["all"], {"static_penalty": 0.15})                       # lift is capped at 3 times: 0.05 * 3
        self.assertEqual(a["stories"]["news"], {"static_penalty": 0.15})
        self.assertIsNone(replace.applied_editorial(stories(9))["all"])

    def test_learned_editorial_reads_clamps_and_never_raises(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertIsNone(replace.learned_editorial(root))
            (root / "_learning").mkdir()
            ap = root / "_learning" / "applied.json"
            ap.write_text(json.dumps({"editorial": {"all": {"size_repeat_penalty": 5, "static_penalty": -3, "other": 1}, "stories": {}}}))
            self.assertEqual(replace.learned_editorial(root), {"size_repeat_penalty": 0.24, "static_penalty": 0.0})
            ap.write_text(json.dumps({"editorial": {"all": {"size_repeat_penalty": "high", "static_penalty": True}}}))
            self.assertIsNone(replace.learned_editorial(root))
            ap.write_text("not json")
            self.assertIsNone(replace.learned_editorial(root))
            ap.write_text(json.dumps({"editorial": {"all": {"static_penalty": 0.1}, "stories": {"news": {"static_penalty": 0.05}}}}))
            self.assertEqual(replace.learned_editorial(root, "news"), {"static_penalty": 0.05})
            self.assertEqual(replace.learned_editorial(root, "interview"), {"static_penalty": 0.1})

    def test_config_with_ignores_unknown_and_bad_numbers(self):
        self.assertEqual(config_with(None), EditorialConfig())
        ec = config_with({"static_penalty": 9, "size_repeat_penalty": 0.0, "w_quality": 0.9, "memory_penalty": 5, "x": 1}, use_size=False)
        self.assertEqual((ec.static_penalty, ec.size_repeat_penalty, ec.w_quality, ec.memory_penalty, ec.use_size), (0.15, 0.12, 0.35, 0.30, False))
        self.assertEqual(config_with({"static_penalty": float("nan")}).static_penalty, 0.0)

    def footage(self):
        return Footage({"a": [shot(6, sig(f"s{i}"), motion=0.1) for i in range(3)] + [shot(6, sig(f"m{i}"), motion=5.0) for i in range(3)],
                        "b": [shot(6, sig(f"t{i}"), motion=0.1) for i in range(3)] + [shot(6, sig(f"n{i}"), motion=5.0) for i in range(3)]})

    def plan(self, ec, secs=24):
        f = self.footage()
        p = plan_auto_shots_scored(f.materials(), secs, CutConfig(), "use", {}, f.probe, f.motion, ec=ec)
        return p, {(d["source"], d["shot_from_s"]) for d in p.decisions if d["decision"] == "selected"}

    def test_no_learning_changes_nothing(self):
        a, ca = self.plan(EditorialConfig())
        b, cb = self.plan(config_with(None))
        self.assertEqual(ca, cb)
        self.assertEqual(a.decisions, b.decisions)
        self.assertEqual(EditorialConfig().static_penalty, 0.0)

    def test_a_learned_penalty_moves_still_shots_back_when_there_is_other_footage(self):
        _, plain = self.plan(EditorialConfig())
        still = {("a", 0.0), ("a", 6.0), ("a", 12.0), ("b", 0.0), ("b", 6.0), ("b", 12.0)}
        self.assertTrue(plain & still)                                        # without learning, still shots are among the ones used
        p, learned = self.plan(config_with({"static_penalty": 0.15}))
        self.assertFalse(learned & still)                                     # with it, the moving ones come first
        self.assertEqual(len(learned), 6)                                     # the length is still filled

    def test_a_still_shot_is_still_used_when_it_is_needed_and_the_log_shows_the_penalty(self):
        f = Footage({"a": [shot(6, sig("x"), motion=0.1), shot(6, sig("y"), motion=5.0)]})
        p = plan_auto_shots_scored(f.materials(), 12, CutConfig(), "use", {}, f.probe, f.motion, ec=config_with({"static_penalty": 0.15}))
        got = {(d["source"], d["shot_from_s"]): d for d in p.decisions if d["decision"] == "selected"}
        self.assertIn(("a", 0.0), got)                                        # never banned
        self.assertEqual(got[("a", 0.0)]["scores"]["still_picture_penalty"], -0.15)
        self.assertNotIn("still_picture_penalty", got[("a", 6.0)]["scores"])


def video(path: Path, shots, fps=25, w=320, h=180):
    """A test video: every shot is its own smooth random picture (same seed = same picture), `move` makes it slide."""
    frames = []
    for seed, secs, *rest in shots:
        move = bool(rest and rest[0])
        rng = np.random.default_rng(abs(hash(seed)) % (2 ** 32) if not isinstance(seed, int) else seed)
        small = rng.integers(20, 235, (9, 16)).astype(np.float32)
        img = np.kron(small, np.ones((20, 20), dtype=np.float32))
        for n in range(int(secs * fps)):
            frames.append((np.roll(img, 4 * n, axis=1) if move else img).astype(np.uint8))
    raw = np.stack(frames).tobytes()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-crf", "12", str(path)], input=raw, check=True)


class EndToEnd(unittest.TestCase):
    def test_a_swapped_shot_is_found_in_real_files(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "feedback" / "clippilot" / "news").mkdir(parents=True)
            (root / "feedback" / "final" / "news").mkdir(parents=True)
            video(root / "feedback" / "clippilot" / "news" / "story1.mp4", [(1, 3), (2, 3), (3, 3), (4, 3)])
            video(root / "feedback" / "final" / "news" / "ravi__story1.mp4", [(1, 3), (99, 3), (3, 3), (4, 3)])
            res = replace.run_pairs(root, faces=False)
            self.assertEqual((res["new"], res["failed"], res["unmatched"]), (1, 0, []))
            rec = replace.load_records(root)[0]
            self.assertEqual(rec["counts"]["replaced"], 1)
            self.assertEqual(rec["counts"]["kept"], 3)
            self.assertTrue(rec["reliable"])
            self.assertEqual((rec["events"][0]["pos"], rec["editor"]), (1, "ravi"))
            self.assertEqual(replace.run_pairs(root, faces=False)["new"], 0)                # read once
            p = replace.report(root)
            self.assertEqual(p["all"]["counts"]["replaced"], 1)
            self.assertTrue((root / "REPLACEMENTS.md").is_file())
            self.assertIn("No steady habit yet", (root / "REPLACEMENTS.md").read_text())
            self.assertEqual(learn.main(["replacements", str(root)]), 0)
            a = learn.write_applied(root)
            self.assertIn("editorial", a)
            self.assertIsNone(a["editorial"]["all"])                                       # one story is not a habit

    def test_a_missing_clippilot_cut_is_reported_not_guessed(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "feedback" / "final").mkdir(parents=True)
            video(root / "feedback" / "final" / "lonely.mp4", [(1, 3), (2, 3)])
            res = replace.run_pairs(root, faces=False)
            self.assertEqual((res["new"], res["unmatched"]), (0, ["lonely.mp4"]))

    def test_feedback_also_writes_the_shot_report(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "feedback" / "clippilot").mkdir(parents=True)
            (root / "feedback" / "final").mkdir(parents=True)
            video(root / "feedback" / "clippilot" / "a.mp4", [(1, 3), (2, 3), (3, 3)])
            video(root / "feedback" / "final" / "a.mp4", [(1, 3), (2, 3), (3, 3)])
            self.assertEqual(learn.main(["feedback", str(root), "--no-sizes"]), 0)
            self.assertTrue((root / "REPLACEMENTS.md").is_file())
            self.assertEqual(replace.load_records(root)[0]["counts"]["replaced"], 0)


if __name__ == "__main__":
    unittest.main()
