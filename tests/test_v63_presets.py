"""V6.3: news presets, the recommended settings and the /api/recommend answer."""
import unittest

from newsedit_core import presets as P
from tests import test_web as tw


class Recommend(unittest.TestCase):
    def test_package_is_the_default_and_everything_is_set(self):
        r = P.recommend("auto", "", [300.0])
        self.assertEqual((r["preset"], r["dur"]), ("package", 60))
        s = r["settings"]
        self.assertEqual((s["strategy"], s["quality"], s["buffer"], s["output"], s["ref_layer"]), ("scored", "skip", False, "timeline", True))

    def test_breaking_uses_bad_pictures_and_is_short(self):
        r = P.recommend("auto", "breaking", [300.0])
        self.assertEqual((r["dur"], r["settings"]["quality"]), (30, "use"))

    def test_the_length_never_goes_over_80_percent_of_the_footage(self):
        r = P.recommend("auto", "package", [40.0, 20.0])
        self.assertEqual(r["dur"], 48)
        self.assertTrue(any("80 %" in n for n in r["notes"]))
        self.assertEqual(P.recommend("auto", "package", [3.0])["dur"], 5)

    def test_block_and_interview_get_no_length(self):
        self.assertIsNone(P.recommend("block", "package", [100.0])["dur"])
        self.assertIsNone(P.recommend("interview", "package", [100.0, 100.0])["dur"])

    def test_interview_settings_depend_on_the_speech_model(self):
        on = P.recommend("interview", "package", [600.0, 600.0], speech_ready=True)["settings"]
        off = P.recommend("interview", "package", [600.0, 600.0], speech_ready=False)
        self.assertEqual((on["tighten"], on["fillers"], on["wide_every"]), ("standard", True, 20))
        self.assertFalse(off["settings"]["fillers"])
        self.assertTrue(any("speech model" in n for n in off["notes"]))
        self.assertEqual(P.recommend("interview", "feature", [600.0, 600.0], True)["settings"]["tighten"], "gentle")

    def test_clips_of_the_same_length_are_suggested_as_an_interview(self):
        self.assertEqual(P.recommend("auto", "package", [600.0, 610.0, 598.0])["suggest_mode"], "interview")
        self.assertIsNone(P.recommend("auto", "package", [600.0, 100.0])["suggest_mode"])
        self.assertIsNone(P.recommend("auto", "package", [30.0, 31.0])["suggest_mode"])
        self.assertIsNone(P.recommend("interview", "package", [600.0, 600.0])["suggest_mode"])

    def test_an_unknown_preset_falls_back_to_package(self):
        self.assertEqual(P.recommend("auto", "nonsense", [300.0])["preset"], "package")


class WebV63(tw.Env):
    def setUp(self):
        super().setUp()
        self.c.login("ed@news.test", "secret-pw")
        self.a, self.b = self.clip("a.mp4"), self.clip("b.mp4")

    def post(self, **kw):
        return self.c.req("POST", "/api/auto", kw)

    def test_interview_clean_up_options_are_stored_with_the_job(self):
        st, js, _ = self.post(mode="interview", clips=[self.a, self.b], wide=1, insync=True, tighten="tight", fillers=True,
                              cleanup_skip=["pause-120", "filler-33"])
        self.assertEqual(st, 201)
        p = self.app.store.get(js["id"])["payload"]
        self.assertEqual((p["tighten"], p["fillers"], p["cleanup_skip"]), ("tight", True, ["pause-120", "filler-33"]))

    def test_clean_up_is_off_unless_asked_and_bad_values_are_refused(self):
        st, js, _ = self.post(mode="interview", clips=[self.a, self.b], wide=1, insync=True)
        p = self.app.store.get(js["id"])["payload"]
        self.assertEqual((p["tighten"], p["fillers"], p["cleanup_skip"]), ("off", False, []))
        for kw in (dict(tighten="aggressive"), dict(cleanup_skip="pause-1"), dict(cleanup_skip=["rm -rf"]), dict(cleanup_skip=[5])):
            self.assertEqual(self.post(mode="interview", clips=[self.a, self.b], wide=1, **kw)[0], 400, kw)

    def test_variety_is_on_by_default_and_can_be_switched_off(self):
        st, js, _ = self.post(mode="auto", clips=[self.a, self.b], dur="5")
        self.assertTrue(self.app.store.get(js["id"])["payload"]["variety"])
        st, js, _ = self.post(mode="auto", clips=[self.a, self.b], dur="5", variety=False)
        self.assertFalse(self.app.store.get(js["id"])["payload"]["variety"])

    def test_recommend_answers_for_the_chosen_clips(self):
        st, js, _ = self.c.req("POST", "/api/recommend", {"mode": "auto", "preset": "breaking", "clips": [self.a, self.b]})
        self.assertEqual(st, 200)
        self.assertEqual((js["preset"], js["settings"]["quality"], js["settings"]["output"]), ("breaking", "use", "timeline"))
        self.assertLessEqual(js["dur"], 30)
        for bad in ({"mode": "nope", "clips": [self.a]}, {"mode": "auto", "clips": []}, {"mode": "auto", "clips": ["/etc/passwd"]}):
            self.assertEqual(self.c.req("POST", "/api/recommend", bad)[0], 400, bad)

    def test_recommend_needs_a_login(self):
        from tests.test_web import Client
        anon = Client(self.c.port)
        self.assertIn(anon.req("POST", "/api/recommend", {"mode": "auto", "clips": [self.a]})[0], (401, 403))


if __name__ == "__main__":
    unittest.main()
