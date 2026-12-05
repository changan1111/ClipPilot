"""V6.6: the sound-based multicam detector, interviews with no wide camera, and anchors (panel and debate formats)."""
import unittest
from pathlib import Path

import numpy as np

from newsedit_core import detect
from newsedit_core.multicam_rules import ShotRules, audio_follow
from tests import golden, test_web as tw
from tests.test_multicam_rules import LOUD, QUIET, fake

RATE = detect.RATE


def speechlike(seed, seconds=100):
    r = np.random.default_rng(seed)
    n = seconds * RATE
    env = np.repeat(r.random(seconds * 4) > 0.45, RATE // 4).astype(np.float32)
    return (r.standard_normal(n).astype(np.float32) * env * 0.2)


class Detector(unittest.TestCase):
    def reader(self, signals):
        return lambda path, start=0.0: signals[path][int(start * RATE): int((start + detect.WINDOW_S) * RATE)]

    def test_cameras_that_hear_the_same_voices_are_one_event(self):
        base = speechlike(1)
        sig = {"a.mp4": base[: 90 * RATE],
               "b.mp4": np.concatenate((np.zeros(3 * RATE, np.float32), base))[: 90 * RATE] * 0.5 + speechlike(5)[: 90 * RATE] * 0.02,
               "c.mp4": base[: 90 * RATE] * 0.3 + speechlike(6)[: 90 * RATE] * 0.02}
        got = detect.looks_multicam(list(sig), reader=self.reader(sig))
        self.assertEqual((got["verdict"], got["checked"]), ("audio", 2))

    def test_one_unrelated_clip_means_no_verdict(self):
        base = speechlike(1)
        sig = {"a.mp4": base[: 90 * RATE], "b.mp4": base[: 90 * RATE] * 0.5, "c.mp4": speechlike(9)[: 90 * RATE]}
        got = detect.looks_multicam(list(sig), reader=self.reader(sig))
        self.assertIsNone(got["verdict"])
        self.assertLess(got["ratios"]["c.mp4"], 3.0)

    def test_silent_or_unreadable_clips_give_no_verdict_not_a_wrong_one(self):
        base = speechlike(1)
        sig = {"a.mp4": base[: 90 * RATE], "b.mp4": np.zeros(90 * RATE, np.float32)}
        self.assertIsNone(detect.looks_multicam(list(sig), reader=self.reader(sig))["verdict"])
        sig["b.mp4"] = None
        self.assertIsNone(detect.looks_multicam(list(sig), reader=lambda p, s=0.0: sig[p] if sig[p] is None else base)["verdict"])

    def test_one_clip_or_too_many_clips_are_not_looked_at(self):
        self.assertIsNone(detect.looks_multicam(["a.mp4"], reader=lambda *a: None)["verdict"])
        self.assertEqual(detect.looks_multicam([f"{i}.mp4" for i in range(9)], reader=lambda *a: None)["checked"], 0)


class Anchors(unittest.TestCase):
    LO, HI = 30, 30 + 25 * 40

    def levels(self):
        n = self.HI - self.LO
        out = {c: [QUIET] * n for c in "ABC"}
        for i in range(n):                                       # B and C each speak for 2 s at the start, so each mic has a speaking level;
            who = "B" if i < 50 else "C" if i < 100 else "A"     # then A gives a long answer: B hears it a little louder than C does,
            for c in "ABC":                                      # both below the silence level
                out[c][i] = LOUD if c == who else (-55.0 if c == "B" else -60.0) if who == "A" else QUIET
        return out

    def during_the_answer(self, rules):
        res = audio_follow(fake(), self.levels(), self.LO, self.HI, rules)
        return {d.camera for d in res.decisions if d.in_frame >= self.LO + 150 and d.out_frame <= 800}

    def test_a_long_answer_is_broken_by_the_anchors_reaction_shot(self):
        self.assertEqual(self.during_the_answer(ShotRules(wide=None)) - {"A"}, {"B"})                          # no anchor: the louder listener
        self.assertEqual(self.during_the_answer(ShotRules(wide=None, cutaway_prefer=("C",))) - {"A"}, {"C"})   # anchor C: C cuts away

    def test_with_no_wide_camera_every_camera_can_be_shown_when_its_person_speaks(self):
        lo, hi = 30, 30 + 25 * 30
        lv = {c: [QUIET] * (hi - lo) for c in "ABC"}
        for cam, (a, b) in {"A": (0, 250), "B": (250, 500), "C": (500, 750)}.items():
            for t in range(a, b):
                lv[cam][t] = LOUD
        res = audio_follow(fake(), lv, lo, hi, ShotRules(wide=None))
        self.assertEqual({d.camera for d in res.decisions}, {"A", "B", "C"})


class Served(tw.Env):
    def setUp(self):
        super().setUp()
        self.c.login("ed@news.test", "secret-pw")
        self.paths = [self.clip(f"{n}.mp4") for n in "abc"]

    def post(self, **kw):
        return self.c.req("POST", "/api/auto", {"mode": "interview", "clips": self.paths, "insync": True, **kw})

    def test_no_wide_camera_and_anchors_are_accepted(self):
        st, js, _ = self.post(wide=-1, anchors=[0, 2])
        self.assertEqual(st, 201, js)
        p = self.app.store.get(js["id"])["payload"]
        self.assertEqual((p["wide"], p["anchors"]), (-1, [0, 2]))

    def test_bad_anchors_and_wide_values_are_refused(self):
        for kw in (dict(wide=-2), dict(wide=3), dict(wide=1, anchors=[1]), dict(anchors=[5]), dict(anchors=[0, 0]),
                   dict(anchors="0"), dict(anchors=[True])):
            self.assertEqual(self.post(**kw)[0], 400, kw)


class SoundDetectionEndToEnd(tw.Env):
    def noise_clip(self, name, seed, delay_ms=0, seconds=15):
        p = self.root / "media" / name
        a = f"anoisesrc=d={seconds}:c=white:r=48000:seed={seed},adelay={delay_ms}|{delay_ms},atrim=0:{seconds},volume=0.2"
        golden._ffmpeg(["-f", "lavfi", "-i", f"testsrc2=s=320x180:r=25:d={seconds}", "-f", "lavfi", "-i", a, "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(p)])
        return str(p)

    def test_clips_with_matching_sound_are_suggested_as_an_interview(self):
        self.c.login("ed@news.test", "secret-pw")
        a, b = self.noise_clip("a.mp4", 7), self.noise_clip("b.mp4", 7, 2000)
        js = self.c.req("POST", "/api/recommend", {"mode": "auto", "preset": "package", "clips": [a, b]})[1]
        self.assertEqual((js["suggest_mode"], js.get("evidence")), ("interview", "audio"))

    def test_an_unrelated_clip_stops_the_suggestion(self):
        self.c.login("ed@news.test", "secret-pw")
        a, b, c = self.noise_clip("a.mp4", 7), self.noise_clip("b.mp4", 7, 2000), self.noise_clip("c.mp4", 99)
        js = self.c.req("POST", "/api/recommend", {"mode": "auto", "preset": "package", "clips": [a, b, c]})[1]
        self.assertIsNone(js["suggest_mode"])


class PlanWithoutWide(tw.Env):
    runner = True

    def wait(self, jid, timeout=240):
        import time
        end = time.time() + timeout
        while time.time() < end:
            j = self.c.req("GET", f"/api/jobs/{jid}")[1]
            if j["state"] in ("done", "failed", "cancelled"):
                return j
            time.sleep(0.3)
        self.fail("job did not finish")

    def test_a_panel_with_three_close_cameras_and_no_wide_is_planned(self):
        self.c.login("ed@news.test", "secret-pw")
        paths = [self.clip(f"{n}.mp4", seconds=14) for n in ("host", "guest1", "guest2")]
        st, js, _ = self.c.req("POST", "/api/auto", {"mode": "interview", "clips": paths, "insync": True, "wide": -1, "anchors": [0],
                                                     "output": "plan", "name": "panel"})
        self.assertEqual(st, 201, js)
        j = self.wait(js["id"])
        self.assertEqual(j["state"], "done", j.get("error"))
        self.assertTrue(j["plan"]["pieces"])


class TalkingOver(unittest.TestCase):
    LO, HI = 30, 30 + 25 * 30

    def levels(self, overlap):
        n = self.HI - self.LO
        out = {c: [QUIET] * n for c in "ABC"}                    # A, B = people with their own mic; C = the wide camera
        spans = {"A": [(0, 260)], "B": [(0, 20), (150, 260)]} if overlap else {"A": [(0, 250)], "B": [(250, 500)]}
        for cam, ss in spans.items():
            for a, b in ss:
                for i in range(a, b):
                    out[cam][i] = LOUD
        return out

    def shots(self, overlap, **kw):
        res = audio_follow(fake(), self.levels(overlap), self.LO, self.HI, ShotRules(wide="C", **kw))
        return [(d.in_frame, d.out_frame, d.camera) for d in res.decisions], res.notes

    def test_two_people_talking_over_each_other_are_shown_on_the_wide(self):
        shots, notes = self.shots(True, overlap_wide=True)
        self.assertTrue(any(c == "C" and 150 <= a <= 260 + 30 for a, b, c in shots), shots)
        self.assertTrue(any("talk over each other" in n for n in notes), notes)

    def test_the_rule_is_off_unless_asked_for(self):
        shots, notes = self.shots(True)
        self.assertFalse(any("talk over each other" in n for n in notes))

    def test_taking_turns_does_not_trigger_it(self):
        shots, notes = self.shots(False, overlap_wide=True)
        self.assertFalse(any("talk over each other" in n for n in notes), notes)

    def test_when_the_mics_hear_everybody_all_the_time_the_rule_stands_down(self):
        n = self.HI - self.LO
        lv = {c: [LOUD] * n for c in "ABC"}                      # every mic at speaking level all the time: nothing separates the speakers
        res = audio_follow(fake(), lv, self.LO, self.HI, ShotRules(wide="C", overlap_wide=True))
        self.assertTrue(any("do not separate the speakers" in x for x in res.notes), res.notes)
        self.assertFalse(any("are shown on the wide camera" in x for x in res.notes))


class FakeFrames:
    """Stand-ins for the frame grab and the face detector: `faces[path]` = how many faces every sampled frame of that clip shows."""
    def __init__(self, faces):
        self.faces = faces

    def grab(self, path, t):
        g = np.zeros((360, 640), np.uint8)
        g[0, 0] = hash(path) % 200 + 1                       # the pixel tells detect() which clip this is
        return g

    def detect(self, gray):
        path = next(p for p in self.faces if hash(p) % 200 + 1 == gray[0, 0])
        return [90] * self.faces[path]


class Scene(unittest.TestCase):
    def run_scene(self, faces):
        from newsedit_core import scene
        f = FakeFrames(faces)
        return scene.describe(list(faces), [60.0] * len(faces), f.grab, f.detect)

    def test_the_camera_that_sees_everybody_is_the_wide(self):
        got = self.run_scene({"wide.mp4": 3, "c1.mp4": 1, "c2.mp4": 1})
        self.assertEqual((got["wide"], got["people"]), (0, 3))

    def test_one_close_camera_per_person_has_no_wide_but_counts_the_people(self):
        got = self.run_scene({"a.mp4": 1, "b.mp4": 1, "c.mp4": 1})
        self.assertEqual((got["wide"], got["people"]), (None, 3))

    def test_nothing_is_claimed_when_no_face_is_found(self):
        got = self.run_scene({"a.mp4": 0, "b.mp4": 0, "c.mp4": 0})
        self.assertEqual((got["wide"], got["people"]), (None, None))

    def test_two_clips_cannot_tell_a_wide_from_two_people(self):
        got = self.run_scene({"a.mp4": 2, "b.mp4": 1})
        self.assertIsNone(got["wide"])

    @unittest.skipUnless(__import__("newsedit_core.scene", fromlist=["x"]).available(), "scikit-image is not installed")
    def test_a_real_face_is_found_in_a_real_clip(self):
        import tempfile
        from skimage import data
        from skimage.io import imsave
        from newsedit_core import scene
        with tempfile.TemporaryDirectory() as d:
            png, mp4 = Path(d) / "f.png", Path(d) / "f.mp4"
            imsave(str(png), data.astronaut())
            golden._ffmpeg(["-loop", "1", "-i", str(png), "-t", "12", "-r", "25", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(mp4)])
            got = scene.look_at_clip(str(mp4), 12.0)
        self.assertGreaterEqual(got["max"], 1, got)


if __name__ == "__main__":
    unittest.main()
