"""Tests for autoreview/state.py: state.json, the "not waiting on me" marks and the run lock.

Run from the repo root: python3 -m unittest tests.test_state
"""

from __future__ import annotations

import datetime as dt
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from autoreview import state


class TempHome(unittest.TestCase):
    """Points STATE_FILE and LOCK_DIR at a temporary folder, so the real ones are never touched."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for name, value in (("STATE_FILE", self.home / "state.json"), ("LOCK_DIR", self.home / "lock"),
                            ("log", lambda msg: None)):
            patcher = mock.patch.object(state, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)


class NotWaiting(unittest.TestCase):
    def test_mark_keeps_the_first_time(self):
        entry = {"not_waiting_since": "2026-12-01T00:00:00+00:00"}
        state.mark_not_waiting(entry)
        self.assertEqual(entry["not_waiting_since"], "2026-12-01T00:00:00+00:00")

    def test_mark_sets_a_utc_time(self):
        entry: dict = {}
        state.mark_not_waiting(entry)
        self.assertEqual(dt.datetime.fromisoformat(entry["not_waiting_since"]).utcoffset(), dt.timedelta(0))

    def test_sync_marks_prs_missing_from_the_search_and_clears_returning_ones(self):
        prs = {
            "o/r#1": {"round": 2},                                              # still open
            "o/r#2": {"round": 1},                                              # merged
            "o/r#3": {"round": 1, "not_waiting_since": "2026-12-01T00:00:00+00:00"},  # back again
        }
        state.sync_waiting(prs, ["o/r#1", "o/r#3", "o/r#9"])
        self.assertNotIn("not_waiting_since", prs["o/r#1"])
        self.assertIn("not_waiting_since", prs["o/r#2"])
        self.assertNotIn("not_waiting_since", prs["o/r#3"])
        self.assertNotIn("o/r#9", prs)  # new PRs in the search aren't added here; process() does that

    def test_sync_leaves_other_fields_alone(self):
        prs = {"o/r#2": {"round": 3, "signature": "live|abc||0"}}
        state.sync_waiting(prs, [])
        self.assertEqual((prs["o/r#2"]["round"], prs["o/r#2"]["signature"]), (3, "live|abc||0"))


class StateFile(TempHome):
    def test_missing_file_is_empty_state(self):
        self.assertEqual(state.load_state(), {})

    def test_save_then_load_round_trips_and_leaves_no_temp_file(self):
        data = {"o/r#1": {"round": 2, "signature": "live|abc||1"}}
        state.save_state(data)
        self.assertEqual(state.load_state(), data)
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), ["state.json"])


class Lock(TempHome):
    def test_only_one_holder_until_released(self):
        self.assertTrue(state.acquire_lock())
        self.assertFalse(state.acquire_lock())
        state.release_lock()
        self.assertTrue(state.acquire_lock())

    def test_a_lock_older_than_30_minutes_is_taken_over(self):
        state.LOCK_DIR.mkdir()
        old = time.time() - 31 * 60
        os.utime(state.LOCK_DIR, (old, old))
        self.assertTrue(state.acquire_lock())
        self.assertGreater(state.LOCK_DIR.stat().st_mtime, old)  # refreshed for the new holder

    def test_release_without_a_lock_is_fine(self):
        state.release_lock()
        self.assertFalse(state.LOCK_DIR.exists())


if __name__ == "__main__":
    unittest.main()
