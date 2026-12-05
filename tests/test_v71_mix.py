"""V7.1: voice-over and music mixed on the finished programme: start, end and dB of each track, measured on the output."""
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np

from newsedit_core import mix
from newsedit_core.fcpxml import probe_media

SR = 48000
F_NAT, F_VO, F_BGM = 1000.0, 440.0, 220.0


def ff(*args):
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-nostdin", *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r


def decode(path):
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                       capture_output=True)
    return np.frombuffer(r.stdout, dtype="<f4")


def level_db(x, f0, a, b):
    """Amplitude (dB) of the tone at f0 in seconds [a, b] of x."""
    seg = x[int(a * SR): int(b * SR)] * np.hanning(int(b * SR) - int(a * SR))
    t = np.arange(len(seg)) / SR
    amp = 2 * abs(np.sum(seg * np.exp(-2j * np.pi * f0 * t))) / np.sum(np.hanning(len(seg)))
    return 20 * np.log10(max(amp, 1e-9))


class Mixing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.prog, cls.vo, cls.bgm, cls.silent = d / "prog.mp4", d / "vo.wav", d / "bgm.wav", d / "silent.mp4"
        ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=10", "-f", "lavfi", "-i", f"sine=f={F_NAT}:r={SR}:d=10", "-c:v", "libx264",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ac", "2", str(cls.prog))
        ff("-f", "lavfi", "-i", f"sine=f={F_VO}:r={SR}:d=6", "-ac", "1", str(cls.vo))
        ff("-f", "lavfi", "-i", f"sine=f={F_BGM}:r={SR}:d=14", "-ac", "2", str(cls.bgm))
        ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=10", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(cls.silent))
        src = decode(cls.prog)
        cls.ref = {"nat": level_db(src, F_NAT, 1.0, 2.0), "vo": level_db(decode(cls.vo), F_VO, 1.0, 2.0),
                   "bgm": level_db(decode(cls.bgm), F_BGM, 1.0, 2.0)}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def r(self, vo=None, bgm=None, nat_db=-12.0, duck_db=0.0, total=10.0):
        m = {"vo": None if vo is None else {"path": str(self.vo), "start": 3.0, "end": 7.0, "from": 0.0, "db": -3.0, "fade": 0.1, **vo},
             "bgm": None if bgm is None else {"path": str(self.bgm), "start": 0.0, "end": None, "from": 0.0, "db": -20.0, "fade": 2.0, **bgm},
             "nat_db": nat_db, "duck_db": duck_db}
        return mix.resolve(m, total, lambda p: probe_media(p)["audio_seconds"])

    def run_mix(self, r, src=None, has_audio=True):
        out = Path(self.tmp.name) / f"out_{len(list(Path(self.tmp.name).glob('out_*')))}.mp4"
        mix.apply_mix(src or self.prog, out, r, 10.0, has_audio, 2)
        return out, decode(out)

    def near(self, got, want, tol=1.5):
        self.assertAlmostEqual(got, want, delta=tol)

    def test_levels_and_timing_of_voice_over_and_music_in_decibels(self):
        r, warns = self.r(vo={}, bgm={}, duck_db=-6.0)
        self.assertEqual(warns, [])
        _, x = self.run_mix(r)
        # before the voice: the clips' own sound is untouched, the music sits 20 dB under its file's level
        self.near(level_db(x, F_NAT, 2.1, 2.4) - self.ref["nat"], 0.0)
        self.near(level_db(x, F_BGM, 2.1, 2.4) - self.ref["bgm"], -20.0)
        self.near(level_db(x, F_VO, 0.3, 2.0) - self.ref["vo"], -60.0, tol=999)           # (a floor: the voice is not there)
        self.assertLess(level_db(x, F_VO, 0.3, 2.0) - self.ref["vo"], -45.0)
        # while the voice speaks: voice at -3 dB, the clips' own sound 12 dB lower, the music 6 dB further down
        self.near(level_db(x, F_VO, 4.0, 6.0) - self.ref["vo"], -3.0)
        self.near(level_db(x, F_NAT, 4.0, 6.0) - self.ref["nat"], -12.0)
        self.near(level_db(x, F_BGM, 4.0, 6.0) - self.ref["bgm"], -26.0)
        # after it: back to normal, the voice is gone
        self.near(level_db(x, F_NAT, 7.7, 7.95) - self.ref["nat"], 0.0)
        self.near(level_db(x, F_BGM, 7.7, 7.95) - self.ref["bgm"], -20.0)
        self.assertLess(level_db(x, F_VO, 7.7, 7.95) - self.ref["vo"], -45.0)

    def test_the_voice_starts_and_ends_on_its_seconds(self):
        r, _ = self.r(vo={"start": 3.0, "end": 6.0}, bgm=None)
        _, x = self.run_mix(r)
        self.assertLess(level_db(x, F_VO, 2.6, 2.9) - self.ref["vo"], -40.0)                # silent just before the start
        self.assertGreater(level_db(x, F_VO, 3.3, 3.6) - self.ref["vo"], -6.0)              # present just after it
        self.assertGreater(level_db(x, F_VO, 5.3, 5.6) - self.ref["vo"], -6.0)              # still there just before the end
        self.assertLess(level_db(x, F_VO, 6.3, 6.6) - self.ref["vo"], -40.0)                # gone just after it

    def test_music_fades_in_and_out_and_stops_at_its_end(self):
        r, _ = self.r(vo=None, bgm={"start": 1.0, "end": 9.0, "fade": 2.0})
        _, x = self.run_mix(r)
        self.assertLess(level_db(x, F_BGM, 0.2, 0.9) - self.ref["bgm"], -40.0)              # not before its start
        self.assertLess(level_db(x, F_BGM, 1.0, 1.3) - self.ref["bgm"], -12.0)              # fading in
        self.near(level_db(x, F_BGM, 4.0, 6.0) - self.ref["bgm"], -20.0)
        self.assertLess(level_db(x, F_BGM, 8.7, 8.95) - self.ref["bgm"], -26.0)             # fading out
        self.assertLess(level_db(x, F_BGM, 9.2, 9.9) - self.ref["bgm"], -40.0)              # not after its end

    def test_the_picture_is_untouched(self):
        r, _ = self.r(vo={}, bgm={})
        out, _ = self.run_mix(r)

        def info(p):
            return subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                                   "stream=codec_name,nb_read_frames,width,height", "-of", "csv=p=0", str(p)], capture_output=True, text=True).stdout.strip()
        self.assertEqual(info(out), info(self.prog))

    def test_a_programme_with_no_sound_still_gets_the_music(self):
        r, _ = self.r(vo=None, bgm={})
        _, x = self.run_mix(r, src=self.silent, has_audio=False)
        self.near(level_db(x, F_BGM, 4.0, 6.0) - self.ref["bgm"], -20.0)


    def test_the_finished_mix_is_put_at_the_loudness_target(self):
        """7.4: the render fixes the programme's loudness, but a voice-over and music change it, so the mix is measured and set again."""
        from newsedit_core.config import RenderProfile
        r, _ = self.r(vo={}, bgm={})

        def lufs(path):
            res = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(path), "-af", "ebur128", "-f", "null", "-"],
                                 capture_output=True, text=True)
            import re as _re
            return float(_re.findall(r"I:\s+(-?\d+\.\d)\s+LUFS", res.stderr)[-1])
        plain = Path(self.tmp.name) / "plain.mp4"
        mix.apply_mix(self.prog, plain, r, 10.0, True, 2)                              # no target: left as mixed
        for target in (-23.0, -16.0):
            out = Path(self.tmp.name) / f"loud_{abs(int(target))}.mp4"
            note = mix.apply_mix(self.prog, out, r, 10.0, True, 2, loudness=RenderProfile(loudness_target=target))
            self.assertIn("LUFS", note)
            self.assertAlmostEqual(lufs(out), target, delta=1.0)
        self.assertGreater(abs(lufs(plain) - (-16.0)), 3.0)                              # the unprocessed mix was NOT at the -16 target
        self.assertEqual(mix.apply_mix(self.prog, Path(self.tmp.name) / "off.mp4", r, 10.0, True, 2,
                                       loudness=RenderProfile(loudness_target=None)), "")

    def test_a_file_shorter_than_its_window_ends_early_and_says_so(self):
        r, warns = self.r(vo={"start": 3.0, "end": 9.9})                                    # the voice file is only 6 s
        self.assertEqual(round(r["vo"]["end"], 1), 9.0)
        self.assertTrue(any("shorter than its window" in w for w in warns), warns)

    def test_windows_that_do_not_fit_the_video_are_refused(self):
        with self.assertRaisesRegex(mix.MixError, "only 10.0 s long"):
            self.r(vo={"start": 3.0, "end": 12.0})
        with self.assertRaisesRegex(mix.MixError, "only 10.0 s long"):
            self.r(bgm={"start": 10.0})


class Settings(unittest.TestCase):
    ok = staticmethod(lambda p: "/media/" + str(p))

    def test_times_are_read_the_way_people_type_them(self):
        self.assertEqual([mix.parse_time(x) for x in ("5", "0:05", "1:30", "1:02:03", 7, "5.5", "", None)], [5, 5, 90, 3723, 7, 5.5, None, None])
        for bad in ("abc", "1:75", "-3", "1:2:3:4"):
            with self.assertRaises(mix.MixError):
                mix.parse_time(bad)

    def test_defaults_voice_at_zero_db_and_music_quiet(self):
        m = mix.parse_mix({"vo": {"path": "vo.wav"}, "bgm": {"path": "m.mp3"}}, self.ok)
        self.assertEqual((m["vo"]["db"], m["bgm"]["db"], m["nat_db"], m["duck_db"]), (0.0, -20.0, -12.0, 0.0))

    def test_bad_settings_are_refused_with_a_message(self):
        for d, msg in (({"vo": {"path": "a.wav", "start": "0:10", "end": "0:05"}}, "must be after the start"),
                       ({"bgm": {"path": "a.wav", "db": 40}}, "outside"),
                       ({"bgm": {"path": "a.wav", "db": "loud"}}, "not a number"),
                       ({"vo": {"path": "a.wav", "start": "x"}}, "not a time"),
                       ({"vo": {"path": "a.wav"}, "nat_db": 5}, "outside")):
            with self.assertRaisesRegex(mix.MixError, msg):
                mix.parse_mix(d, self.ok)

    def test_no_track_means_no_mix(self):
        self.assertIsNone(mix.parse_mix({"vo": {"path": ""}, "bgm": None}, self.ok))
        self.assertIsNone(mix.parse_mix(None, self.ok))


if __name__ == "__main__":
    unittest.main()


from tests import test_web as tw  # noqa: E402


class ThroughTheServer(tw.Env):
    runner = True

    def setUp(self):
        super().setUp()
        self.c.login("ed@news.test", "secret-pw")
        self.vo = self.root / "media" / "voice.wav"
        self.bg = self.root / "media" / "slow music.mp3"
        ff("-f", "lavfi", "-i", f"sine=f={F_VO}:r={SR}:d=8", "-ac", "1", str(self.vo))
        ff("-f", "lavfi", "-i", f"sine=f={F_BGM}:r={SR}:d=12", "-ac", "2", str(self.bg))
        self.paths = [self.clip("a.mp4", seconds=8), self.clip("b.mp4", seconds=8)]

    def wait(self, jid, timeout=240):
        import time
        end = time.time() + timeout
        while time.time() < end:
            j = self.c.req("GET", f"/api/jobs/{jid}")[1]
            if j["state"] in ("done", "failed", "cancelled"):
                return j
            time.sleep(0.3)
        self.fail("job did not finish")

    def body(self, **kw):
        return {"mode": "auto", "clips": self.paths, "name": "story", "dur": "10", "buffer": False, "quality": "skip",
                "variety": True, "protect": "", "strategy": "scored", "story_text": "", "clip_notes": "", **kw}

    def test_audio_files_are_found_by_name_and_by_path(self):
        js = self.c.req("POST", "/api/resolve", {"names": ["voice.wav", "slow music.mp3"], "kind": "audio"})[1]
        self.assertEqual(len(js["resolved"]["voice.wav"]), 1)
        self.assertEqual(len(js["resolved"]["slow music.mp3"]), 1)
        v = self.c.req("POST", "/api/verify", {"paths": [str(self.vo), "/etc/passwd"], "kind": "audio"})[1]["verified"]
        self.assertEqual([x["ok"] for x in v], [True, False])
        ff("-f", "lavfi", "-i", f"sine=f={F_VO}:r={SR}:d=2", str(self.root / "media" / "note.flac"))
        self.assertEqual(self.c.req("POST", "/api/resolve", {"names": ["note.flac"]})[1]["resolved"]["note.flac"], [])          # not offered as a clip
        self.assertEqual(len(self.c.req("POST", "/api/resolve", {"names": ["note.flac"], "kind": "audio"})[1]["resolved"]["note.flac"]), 1)

    def test_bad_mix_settings_are_refused_with_the_reason(self):
        for mixd, msg in (({"vo": {"path": str(self.vo), "start": "0:09", "end": "0:05"}}, "must be after the start"),
                          ({"bgm": {"path": str(self.bg), "db": 99}}, "outside"),
                          ({"bgm": {"path": "/etc/passwd"}}, "not an audio file inside a media folder")):
            st, js, _ = self.c.req("POST", "/api/auto", {**self.body(output="timeline"), "mix": mixd})
            self.assertEqual(st, 400, js)
            self.assertIn(msg, js["error"])

    def test_a_window_past_the_end_of_the_video_stops_the_job_with_a_clear_message(self):
        st, js, _ = self.c.req("POST", "/api/auto", {**self.body(output="timeline"), "mix": {"vo": {"path": str(self.vo), "start": "0:03", "end": "0:30"}}})
        self.assertEqual(st, 201, js)
        j = self.wait(js["id"])
        self.assertEqual(j["state"], "failed")
        self.assertIn("only", j["error"])

    def test_the_timeline_carries_the_voice_over_and_the_music_at_their_levels(self):
        mixd = {"vo": {"path": str(self.vo), "start": "0:01", "end": "0:05", "db": -3},
                "bgm": {"path": str(self.bg), "start": "0:00", "db": -22}}
        st, js, _ = self.c.req("POST", "/api/auto", {**self.body(output="timeline"), "mix": mixd})
        self.assertEqual(st, 201, js)
        j = self.wait(js["id"])
        self.assertEqual(j["state"], "done", j.get("error"))
        xml = (self.app.timeline_dir() / j["timeline"]).read_text()
        self.assertIn('name="VOICE-OVER"', xml)
        self.assertIn('name="MUSIC"', xml)
        self.assertIn('amount="-3dB"', xml)
        self.assertIn('amount="-22dB"', xml)
        self.assertIn('lane="-3"', xml)
        self.assertIn('lane="-4"', xml)
        self.assertTrue(any("not in the timeline file" in w for w in j.get("warnings", [])))

    def test_a_rendered_video_with_a_mix_is_made_and_delivered(self):
        mixd = {"vo": {"path": str(self.vo), "start": "0:01", "end": "0:05", "db": -3},
                "bgm": {"path": str(self.bg), "start": "0:00", "end": "0:06", "db": -22}}
        st, js, _ = self.c.req("POST", "/api/auto", {**self.body(output="render"), "mix": mixd})
        self.assertEqual(st, 201, js)
        j = self.wait(js["id"], 300)
        self.assertEqual(j["state"], "done", j.get("error"))
        # 7.4: the delivered video is at the channel loudness target (-23 LUFS by default) AFTER the voice-over and music were added
        import re as _re
        delivered = [f for f in (self.root / "play").rglob("*") if f.is_file() and f.suffix.lower() in (".mp4", ".mxf", ".mov")]
        self.assertTrue(delivered, list((self.root / "play").rglob("*")))
        res = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(delivered[0]), "-af", "ebur128", "-f", "null", "-"], capture_output=True, text=True)
        self.assertAlmostEqual(float(_re.findall(r"I:\s+(-?\d+\.\d)\s+LUFS", res.stderr)[-1]), -23.0, delta=1.5)
