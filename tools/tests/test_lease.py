"""Tests for the genericized single-writer lease and turn markers."""
from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.lease import Lease, LeaseError, LeaseHeld, LeaseLost, TurnMarkers  # noqa: E402


class LeaseTests(unittest.TestCase):
    def test_acquire_and_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            lease = Lease(tmp, ttl_seconds=60)
            meta = lease.acquire("alpha", 1)
            self.assertEqual(meta["holder"], "alpha")
            self.assertEqual(meta["turn"], 1)
            status = lease.status()
            self.assertIsNotNone(status)
            self.assertEqual(status["holder"], "alpha")
            self.assertFalse(status["expired"])
            lease.release()
            self.assertIsNone(lease.status())

    def test_second_writer_is_refused_while_lease_is_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = Lease(tmp, ttl_seconds=60)
            second = Lease(tmp, ttl_seconds=60)
            first.acquire("alpha", 1)
            with self.assertRaises(LeaseHeld) as ctx:
                second.acquire("beta", 2)
            self.assertEqual(ctx.exception.holder["holder"], "alpha")
            self.assertIsNone(second.held)

    def test_expired_lease_is_reclaimed(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = Lease(tmp, ttl_seconds=0.05)
            second = Lease(tmp, ttl_seconds=0.05)
            first.acquire("alpha", 1)
            time.sleep(0.08)
            status = second.status()
            self.assertIsNotNone(status)
            self.assertTrue(status["expired"])
            meta = second.acquire("beta", 2)
            self.assertEqual(meta["holder"], "beta")
            with self.assertRaises(LeaseLost):
                first.release()

    def test_release_without_hold_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            lease = Lease(tmp)
            with self.assertRaises(LeaseError):
                lease.release()

    def test_context_manager_releases_after_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            lease = Lease(tmp, ttl_seconds=60)
            with self.assertRaises(RuntimeError):
                with lease.hold("alpha", 3):
                    raise RuntimeError("boom")
            self.assertIsNone(lease.status())

    def test_malformed_lease_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            lease = Lease(tmp, ttl_seconds=60)
            lease.lease_path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(LeaseError):
                lease.acquire("alpha", 1)

    def test_turn_marker_second_start_is_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            markers = TurnMarkers(tmp)
            first = markers.start("alpha", 4)
            self.assertFalse(first["replay"])
            second = markers.start("alpha", 4)
            self.assertTrue(second["replay"])
            self.assertEqual(second["started_at"], first["started_at"])
            self.assertFalse(markers.start("alpha", 5)["replay"])


if __name__ == "__main__":
    unittest.main()
