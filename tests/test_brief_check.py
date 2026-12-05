"""The printed statement check: the words of a range, sentence by sentence, with doubtful words marked (brief.check_range)."""
import tempfile
import unittest
from pathlib import Path

import numpy as np

from newsedit_core import brief
from newsedit_core.words import Word


def speech(start, sentences, p=0.9, low=()):
    """Fake model output: each sentence 6 words of 0.35 s with 0.4 s gaps inside and a 1 s pause after. `low` = word numbers with low certainty."""
    ws, t, n = [], start, 0
    for s in range(sentences):
        for k in range(6):
            txt = f"w{s}{k}" + ("." if k == 5 else "")
            ws.append(Word(t, t + 0.35, txt, 0.3 if n in low else p))
            t += 0.4 if k < 5 else 1.4
            n += 1
    return ws


class Check(unittest.TestCase):
    def run_check(self, ws, a, b):
        return brief.check_range("clip.mp4", a, b, transcribe=lambda audio: ws, audio=np.zeros(16000, dtype=np.float32))

    def test_sentences_with_times_and_a_clean_range(self):
        ws = speech(10.0, 4)                                   # sentences start at 10.0, 13.4, 16.8
        a, b = ws[0].start, ws[17].end                         # the first three sentences
        r = self.run_check(ws, a, b)
        self.assertEqual((len(r["lines"]), r["words"]), (3, 18))
        self.assertEqual(r["lines"][0]["text"], "w00 w01 w02 w03 w04 w05.")
        self.assertTrue(r["ends_on_sentence"])
        self.assertTrue(r["starts_after_a_pause"])
        self.assertEqual((r["confidence"], r["low_words"]), ("high", 0))
        txt = brief.render_check("clip.mp4", r)
        self.assertIn("Ends where a sentence ends: yes", txt)
        self.assertIn("[10.0 - 12.3]", txt)
        self.assertIn("names are right", txt)

    def test_doubtful_words_are_marked_and_lower_the_certainty(self):
        ws = speech(10.0, 3, low={1, 2, 3, 4, 5, 6, 7, 8})
        r = self.run_check(ws, ws[0].start, ws[-1].end)
        self.assertEqual(r["low_words"], 8)
        self.assertIn("w01?", r["lines"][0]["text"])
        self.assertNotIn("w00?", r["lines"][0]["text"])
        self.assertEqual(r["confidence"], "medium")
        self.assertIn("8 word(s) marked ?", brief.render_check("c", r))

    def test_a_range_that_stops_mid_sentence_is_said_so(self):
        ws = speech(10.0, 3)
        r = self.run_check(ws, ws[0].start, ws[9].end)         # stops after the 4th word of the 2nd sentence
        self.assertFalse(r["ends_on_sentence"])
        self.assertIn("NO - it may end in the middle of a sentence", brief.render_check("c", r))

    def test_a_range_that_starts_mid_sentence_is_said_so(self):
        ws = speech(10.0, 3)
        r = self.run_check(ws, ws[3].start, ws[-1].end)
        self.assertFalse(r["starts_after_a_pause"])
        self.assertIn("NO - it may start in the middle of a sentence", brief.render_check("c", r))

    def test_no_speech_in_the_range(self):
        r = self.run_check(speech(10.0, 2), 100.0, 110.0)
        self.assertEqual(r["lines"], [])
        self.assertIn("No speech was recognised", brief.render_check("c", r))

    def test_times_can_be_written_three_ways_and_bad_ones_are_refused(self):
        self.assertEqual(brief.parse_range("324s-370.5s"), (324.0, 370.5))
        self.assertEqual(brief.parse_range("5:24 to 6:10"), (324.0, 370.0))
        self.assertEqual(brief.parse_range("324 - 370"), (324.0, 370.0))
        for bad in ("324", "370s-324s", "a-b", "1:2:3:4-5"):
            with self.assertRaises(ValueError):
                brief.parse_range(bad)

    def test_the_word_times_of_a_partial_read_are_put_back_on_the_clip_time(self):
        seen = {}
        def model(audio):                                      # the model sees only the part around the range: its times start at 0
            seen["n"] = len(audio)
            return speech(1.0, 2)
        orig = brief.read_audio
        brief.read_audio = lambda path, start=0.0, seconds=None: (seen.update(start=start, seconds=seconds) or np.zeros(16000, dtype=np.float32))
        try:
            r = brief.check_range("c.mp4", 325.0, 328.0, transcribe=model)
        finally:
            brief.read_audio = orig
        self.assertEqual((seen["start"], seen["seconds"]), (324.0, 5.0))
        self.assertEqual(r["lines"][0]["from_s"], 325.0)       # 1.0 in the part + 324.0

    def test_the_command_prints_and_saves_the_check(self):
        from newsedit_core import words
        ws = speech(1.0, 3)                                    # the part read starts 1 s before the range (at 9 s): word times are from there
        orig = (words.available, words.release, words.transcribe_audio, brief.read_audio)
        words.available, words.release = (lambda: True), (lambda: None)
        words.transcribe_audio = lambda audio: ws
        brief.read_audio = lambda *a, **k: np.zeros(16000, dtype=np.float32)
        try:
            with tempfile.TemporaryDirectory() as d:
                out = Path(d) / "check.txt"
                self.assertEqual(brief.main(["clip.mp4", "--range", "10s-18s", "--out", str(out)]), 0)
                self.assertIn("STATEMENT CHECK", out.read_text(encoding="utf-8"))
                self.assertEqual(brief.main(["clip.mp4", "--range", "nonsense"]), 2)
        finally:
            words.available, words.release, words.transcribe_audio, brief.read_audio = orig


if __name__ == "__main__":
    unittest.main()
