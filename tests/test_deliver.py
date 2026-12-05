import os
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from newsedit_core import (DeliveryProfile, DeliverError, VerificationFailed, deliver, flush, pending)
import importlib

deliver_module = importlib.import_module("newsedit_core.deliver")
from newsedit_core.proc import Cancelled
from tests.golden import make_programme

FAST = DeliveryProfile(retries=1, retry_delay=0.0, free_space_margin=0)


def leftovers(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


class DeliverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        make_programme(cls.root / "show.mp4")
        make_programme(cls.root / "bad.mp4", gap=(1, 5))
        make_programme(cls.root / "other.mp4", seconds=5)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        self.dest = Path(tempfile.mkdtemp(dir=self.root))
        self.staging = self.root / f"staging-{self.dest.name}"

    def test_delivers_atomically_with_report(self):
        r = deliver(self.root / "show.mp4", self.dest, delivery=FAST, expected_frames=150)
        self.assertEqual(r.state, "delivered")
        self.assertEqual((self.dest / "show.mp4").read_bytes(), (self.root / "show.mp4").read_bytes())
        self.assertEqual(leftovers(self.dest), ["show.mp4", "show.qc.txt"])
        self.assertIn("Verification: PASSED", (self.dest / "show.qc.txt").read_text())

    def test_failed_verification_never_touches_the_destination(self):
        with self.assertRaises(VerificationFailed) as cm:
            deliver(self.root / "bad.mp4", self.dest, staging_dir=self.staging, delivery=FAST)
        self.assertFalse(cm.exception.result.passed)
        self.assertEqual(leftovers(self.dest), [])
        self.assertFalse(self.staging.exists())

    def test_wrong_planned_length_is_refused(self):
        with self.assertRaises(VerificationFailed):
            deliver(self.root / "show.mp4", self.dest, expected_frames=100, delivery=FAST)
        self.assertEqual(leftovers(self.dest), [])

    def test_running_twice_is_harmless(self):
        deliver(self.root / "show.mp4", self.dest, delivery=FAST)
        r = deliver(self.root / "show.mp4", self.dest, delivery=FAST)
        self.assertEqual(r.state, "already_delivered")
        self.assertEqual(leftovers(self.dest), ["show.mp4", "show.qc.txt"])

    def test_different_file_with_same_name_needs_overwrite(self):
        deliver(self.root / "show.mp4", self.dest, delivery=FAST)
        before = (self.dest / "show.mp4").read_bytes()
        with self.assertRaises(DeliverError) as cm:
            deliver(self.root / "other.mp4", self.dest, name="show.mp4", delivery=FAST, staging_dir=self.staging)
        self.assertIn("already exists", str(cm.exception))
        self.assertEqual((self.dest / "show.mp4").read_bytes(), before)
        self.assertFalse(self.staging.exists())                       # a name clash is not an outage
        r = deliver(self.root / "other.mp4", self.dest, name="show.mp4", delivery=replace(FAST, overwrite=True))
        self.assertEqual(r.state, "delivered")
        self.assertEqual((self.dest / "show.mp4").read_bytes(), (self.root / "other.mp4").read_bytes())

    def test_bad_names_are_refused(self):
        for bad in ("../x.mp4", "a/b.mp4", ".hidden.mp4", ""):
            with self.assertRaises(DeliverError, msg=bad):
                deliver(self.root / "show.mp4", self.dest, name=bad or "/", delivery=FAST)

    def test_missing_destination_is_staged_not_created_then_flushed(self):
        gone = self.root / "mount" / "playout"                     # an unmounted share
        r = deliver(self.root / "show.mp4", gone, staging_dir=self.staging, delivery=FAST)
        self.assertEqual(r.state, "waiting")
        self.assertFalse(gone.parent.exists(), "must not create the destination folder")
        waiting = pending(self.staging)
        self.assertEqual([p.name for p in waiting], ["show.mp4"])
        self.assertTrue(waiting[0].last_error)
        # still down: stays waiting
        self.assertEqual(flush(self.staging, FAST)[0].state, "waiting")
        self.assertEqual(len(pending(self.staging)), 1)
        # share comes back
        gone.mkdir(parents=True)
        out = flush(self.staging, FAST)
        self.assertEqual([d.state for d in out], ["delivered"])
        self.assertEqual((gone / "show.mp4").read_bytes(), (self.root / "show.mp4").read_bytes())
        self.assertEqual(pending(self.staging), [])
        self.assertEqual(leftovers(self.staging), [])
        self.assertEqual(leftovers(gone), ["show.mp4", "show.qc.txt"])

    def test_missing_destination_without_staging_explains(self):
        with self.assertRaises(DeliverError) as cm:
            deliver(self.root / "show.mp4", self.root / "nowhere", delivery=FAST)
        self.assertIn("staging", str(cm.exception))

    def test_flush_after_crash_between_rename_and_cleanup_is_idempotent(self):
        gone = self.root / "later" / f"p-{self.dest.name}"
        deliver(self.root / "show.mp4", gone, staging_dir=self.staging, delivery=FAST)
        gone.mkdir(parents=True)
        job = pending(self.staging)[0]
        (gone / "show.mp4").write_bytes((job.directory / "show.mp4").read_bytes())    # already in place
        self.assertEqual(flush(self.staging, FAST)[0].state, "already_delivered")
        self.assertEqual(pending(self.staging), [])

    def test_damaged_staged_copy_is_not_delivered(self):
        gone = self.root / "later2" / f"p-{self.dest.name}"
        deliver(self.root / "show.mp4", gone, staging_dir=self.staging, delivery=FAST)
        gone.mkdir(parents=True)
        media = pending(self.staging)[0].directory / "show.mp4"
        data = bytearray(media.read_bytes())
        data[len(data) // 2] ^= 0xFF
        media.write_bytes(bytes(data))
        out = flush(self.staging, FAST)
        self.assertEqual(out[0].state, "waiting")
        self.assertIn("damaged", out[0].error)
        self.assertEqual(leftovers(gone), [])
        self.assertEqual(len(pending(self.staging)), 1)

    def test_bad_write_to_the_share_is_caught_and_leaves_no_partial_file(self):
        with mock.patch.object(deliver_module, "_readback_hash", return_value="0" * 64):
            r = deliver(self.root / "show.mp4", self.dest, staging_dir=self.staging, delivery=FAST)
        self.assertEqual(r.state, "waiting")
        self.assertEqual(leftovers(self.dest), [])
        self.assertIn("read back", r.error)

    def test_full_destination_is_treated_as_unavailable(self):
        real = deliver_module.shutil.disk_usage

        def usage(path):
            u = real(path)
            return u._replace(free=0) if Path(path) == self.dest else u

        with mock.patch.object(deliver_module.shutil, "disk_usage", side_effect=usage):
            r = deliver(self.root / "show.mp4", self.dest, staging_dir=self.staging, delivery=FAST)
        self.assertEqual(r.state, "waiting")
        self.assertIn("free space", r.error)
        self.assertEqual(leftovers(self.dest), [])

    def test_stale_temporary_copies_are_cleaned_fresh_ones_kept(self):
        old = self.dest / ".deliver-aaaa-x.mp4.part"
        new = self.dest / ".deliver-bbbb-y.mp4.part"
        old.write_bytes(b"x")
        new.write_bytes(b"y")
        t = time.time() - 48 * 3600
        os.utime(old, (t, t))
        deliver(self.root / "show.mp4", self.dest, delivery=FAST)
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())

    def test_cancel_leaves_nothing_behind(self):
        ev = threading.Event()
        ev.set()
        with self.assertRaises(Cancelled):
            deliver(self.root / "show.mp4", self.dest, delivery=FAST, cancel=ev)
        self.assertEqual(leftovers(self.dest), [])

    def test_progress_is_reported(self):
        seen = []
        deliver(self.root / "show.mp4", self.dest, delivery=replace(FAST, copy_chunk=20000),
                progress=lambda s, d, t: seen.append((s, d, t)))
        self.assertEqual(seen[0][0], "verify")
        copies = [x for x in seen if x[0] == "copy"]
        self.assertTrue(len(copies) > 1)
        self.assertEqual(copies[-1][1], copies[-1][2])


class RenderToPlayout(unittest.TestCase):
    """Stage 3 output goes straight through stage 4."""

    def test_rendered_programme_verifies_and_delivers(self):
        from fractions import Fraction
        from newsedit_core import EDL, conform, render
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            make_programme(root / "src.mp4", seconds=8)
            cache = root / "cache"
            res = conform(root / "src.mp4", cache)
            edl = EDL("bulletin", Fraction(25))
            edl.add_source("A", res)
            edl.add_ranges("A", [(10, 60), (100, 180)], total_frames=200)
            out = root / "render" / "bulletin.mp4"
            render(edl, cache, out)
            play = root / "playout"
            play.mkdir()
            r = deliver(out, play, expected_frames=edl.total_frames, delivery=FAST)
            self.assertEqual(r.state, "delivered", r.verify.report())
            text = (play / "bulletin.qc.txt").read_text()
            self.assertIn("QC report: bulletin", text)            # stage 3 report kept
            self.assertIn("Verification: PASSED", text)           # stage 4 report added


if __name__ == "__main__":
    unittest.main()
