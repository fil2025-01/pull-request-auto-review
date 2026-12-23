"""Tests for autoreview/report.py: how `review-status` groups PRs, and the log and draft readers.

Run from the repo root: python3 -m unittest tests.test_report
"""

from __future__ import annotations

import datetime as dt
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from autoreview import report
from autoreview.config import CONFIG

DRAFT_TS = 1_800_000_000.0
APPROVE = {"event": "APPROVE", "body": "Every comment has been handled."}


def draft(**fields) -> tuple[float, dict]:
    return DRAFT_TS, {"mode": "live", **fields}


def verdicts(*names: str) -> list[dict]:
    return [{"thread": f"T{i}", "verdict": v, "reply": ""} for i, v in enumerate(names, start=1)]


class Classify(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(CONFIG, {"max_rounds": 3})
        patcher.start()
        self.addCleanup(patcher.stop)

    def group(self, entry=None, d=None, error=None) -> tuple[str, str]:
        return report.classify("o/r#1", entry or {}, d, error)

    def test_error_newer_than_the_draft_wins(self):
        self.assertEqual(self.group(d=draft(approve=APPROVE), error=(DRAFT_TS + 1, "gh exited 1")),
                         ("error", "gh exited 1"))

    def test_error_older_than_the_draft_is_ignored(self):
        self.assertEqual(self.group(d=draft(approve=APPROVE), error=(DRAFT_TS - 1, "old"))[0], "approved")

    def test_error_note_is_cut_to_110_characters(self):
        self.assertEqual(len(self.group(error=(1.0, "x" * 300))[1]), 110)

    def test_past_max_rounds_needs_you(self):
        self.assertEqual(self.group(entry={"round": 4}, d=draft(approve=APPROVE)),
                         ("needs_you", "stopped after 3 rounds"))

    def test_at_max_rounds_is_still_handled_normally(self):
        self.assertEqual(self.group(entry={"round": 3}, d=draft(approve=APPROVE))[0], "approved")

    def test_no_draft_is_seen(self):
        self.assertEqual(self.group(), ("seen", "no review posted by this job"))

    def test_approval_posted_only_in_live_mode(self):
        self.assertEqual(self.group(d=draft(approve=APPROVE)), ("approved", "approved"))
        self.assertEqual(self.group(d=draft(approve=APPROVE, mode="comment-only")),
                         ("ready", "draft only (comment-only mode)"))

    def test_review_with_findings_waits_on_the_author(self):
        findings = [{"severity": "must-fix"}, {"severity": "minor"}, {"severity": "must-fix"}]
        self.assertEqual(self.group(d=draft(action="review", findings=findings)),
                         ("waiting_author", "3 comment(s) posted, 2 must fix"))

    def test_review_without_must_fix_has_no_must_fix_note(self):
        self.assertEqual(self.group(d=draft(action="review", findings=[{"severity": "minor"}]))[1],
                         "1 comment(s) posted")

    def test_review_without_findings_waits_on_github(self):
        self.assertEqual(self.group(d=draft(action="review", findings=[])),
                         ("waiting_checks", "no problems found, approval held back"))

    def test_needs_human_verdict_needs_you(self):
        d = draft(action="recheck", verdicts=verdicts("needs_human", "not_addressed", "addressed"))
        self.assertEqual(self.group(d=d), ("needs_you", "1 comment(s) need your decision"))

    def test_unsettled_verdicts_wait_on_the_author(self):
        d = draft(action="recheck", verdicts=verdicts("not_addressed", "addressed", "not_addressed"))
        self.assertEqual(self.group(d=d), ("waiting_author", "2 comment(s) not fixed yet"))

    def test_settled_verdicts_with_new_findings_wait_on_the_author(self):
        d = draft(action="recheck", verdicts=verdicts("addressed", "pushback_accepted"), review={"body": ""})
        self.assertEqual(self.group(d=d), ("waiting_author", "new comments on the latest changes"))

    def test_everything_settled_waits_on_github(self):
        d = draft(action="recheck", verdicts=verdicts("addressed", "pushback_accepted"))
        self.assertEqual(self.group(d=d), ("waiting_checks", "every comment handled, approval held back"))


class Ago(unittest.TestCase):
    def test_minutes_hours_days(self):
        now = time.time()
        self.assertEqual(report.ago(None), "-")
        self.assertEqual(report.ago(now - 5 * 60), "5m ago")
        self.assertEqual(report.ago(now - 3 * 3600), "3h ago")
        self.assertEqual(report.ago(now - 2 * 86400), "2d ago")


class LastErrors(unittest.TestCase):
    def test_keeps_the_last_error_per_pr_and_ignores_other_lines(self):
        lines = [
            "2026-12-23T10:00:00 NOTIFY error: o/r#1: first",
            "2026-12-23T10:05:00 o/r#1: RECHECK abc → def, 1 open thread(s)",
            "2026-12-23T10:10:00 NOTIFY error: o/r#1: second",
            "2026-12-23T10:12:00 NOTIFY needs you: o/r#2: 1 thread(s) need your call",
        ]
        errors = report.last_errors(lines)
        self.assertEqual(list(errors), ["o/r#1"])
        self.assertEqual(errors["o/r#1"], (dt.datetime(2026, 12, 23, 10, 10).timestamp(), "second"))


class LatestDrafts(unittest.TestCase):
    def test_newest_draft_per_pr_in_watched_repos_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            drafts = Path(tmp) / "drafts"
            drafts.mkdir()
            files = {
                "geekeeasia-value-chain-v2-7-aaaaaaaa-100.json": {"n": "old"},
                "geekeeasia-value-chain-v2-7-bbbbbbbb-200.json": {"n": "new"},
                "geekeeasia-costs-9-cccccccc-150.json": {"n": "costs"},
                "other-repo-1-dddddddd-300.json": {"n": "not watched"},
                "notes.json": {"n": "not a draft name"},
            }
            for name, body in files.items():
                (drafts / name).write_text(json.dumps(body))
            (drafts / "geekeeasia-costs-9-eeeeeeee-400.json").write_text("{half-written")

            with mock.patch.object(report, "HOME", Path(tmp)), \
                 mock.patch.dict(CONFIG, {"repos": ["geekeeasia/value-chain-v2", "geekeeasia/costs"]}):
                found = report.latest_drafts()

        self.assertEqual(found, {
            "geekeeasia/value-chain-v2#7": (200.0, {"n": "new"}),
            "geekeeasia/costs#9": (150.0, {"n": "costs"}),
        })


if __name__ == "__main__":
    unittest.main()
