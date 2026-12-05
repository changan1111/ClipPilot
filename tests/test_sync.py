import unittest

import numpy as np

from newsedit_core.sync import SyncError, gcc_phat

FS = 8000


def noise(seconds, seed=1):
    return np.random.default_rng(seed).standard_normal(int(seconds * FS))


def delay(x, seconds):
    n = int(round(seconds * FS))
    return np.concatenate((np.zeros(n), x)) if n >= 0 else x[-n:]


class Sync(unittest.TestCase):
    def test_known_offsets(self):
        ref = noise(10)
        for off in (0.0, 0.04, 0.7, 3.25, -1.52):
            with self.subTest(off):
                r = gcc_phat(ref, delay(ref, off), FS, max_lag_s=10)
                self.assertAlmostEqual(r.lag_seconds, off, delta=0.001)
                self.assertTrue(r.confident, r.ratio)
                self.assertEqual(r.lag_frames, round(off * 25))

    def test_survives_gain_and_noise(self):
        ref = noise(10)
        sig = 0.2 * delay(ref, 0.52) + 0.05 * noise(10.6, seed=9)[: len(delay(ref, 0.52))]
        r = gcc_phat(ref, sig, FS, max_lag_s=5)
        self.assertAlmostEqual(r.lag_seconds, 0.52, delta=0.001)
        self.assertTrue(r.confident)

    def test_heavy_noise_still_correct_but_lower_confidence(self):
        ref = noise(10)
        d = delay(ref, 0.8)
        sig = d + 3.0 * noise(10.8, seed=5)[: len(d)]
        r = gcc_phat(ref, sig, FS, max_lag_s=5)
        self.assertAlmostEqual(r.lag_seconds, 0.8, delta=0.001)

    def test_unrelated_audio_is_flagged(self):
        r = gcc_phat(noise(10, 1), noise(10, 2), FS, max_lag_s=5)
        self.assertTrue(r.needs_review, r.ratio)

    def test_noisy_repeating_sound_is_flagged(self):
        # A metronome under background noise: the 0.5 s repeats compete with the true lag.
        rng = np.random.default_rng(3)
        t = np.arange(10 * FS) / FS
        click = np.sin(2 * np.pi * 900 * t) * (np.mod(t, 0.5) < 0.02)
        a = click + 0.05 * rng.standard_normal(len(click))
        b = delay(click, 1.62)
        b = b + 0.05 * rng.standard_normal(len(b))
        r = gcc_phat(a, b, FS, max_lag_s=3)
        self.assertTrue(r.needs_review, r.ratio)
        spacing = sorted(abs(c.lag_seconds - r.lag_seconds) for c in r.candidates[1:])
        self.assertAlmostEqual(spacing[0], 0.5, delta=0.01)     # runner-ups sit one repeat away

    def test_clean_repeating_sound_is_still_resolved(self):
        t = np.arange(10 * FS) / FS
        click = np.sin(2 * np.pi * 900 * t) * (np.mod(t, 0.5) < 0.02)
        r = gcc_phat(click, delay(click, 1.62), FS, max_lag_s=3)
        self.assertAlmostEqual(r.lag_seconds, 1.62, delta=0.001)

    def test_silence_is_an_error(self):
        with self.assertRaises(SyncError):
            gcc_phat(np.zeros(FS), noise(1), FS)

    def test_off_grid_reported(self):
        ref = noise(10)
        r = gcc_phat(ref, delay(ref, 0.5), FS, max_lag_s=2)       # 0.5 s = 12.5 frames
        self.assertAlmostEqual(abs(r.off_grid_ms), 20.0, delta=1.0)


if __name__ == "__main__":
    unittest.main()
