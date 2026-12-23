"""Tests for autoreview/payloads.py: what gets posted to GitHub, built without any I/O.

Run from the repo root: python3 -m unittest tests.test_payloads
"""

from __future__ import annotations

import unittest

from autoreview.config import MARKER_RE
from autoreview.payloads import (
    approval,
    comment_body,
    commentable_lines,
    private_notes,
    reply_body,
    review_payload,
    split_findings,
)

DIFF = """\
diff --git a/app/Foo.php b/app/Foo.php
--- a/app/Foo.php
+++ b/app/Foo.php
@@ -10,4 +10,5 @@ class Foo
 context line 10
-removed old line
+added line 11
+added line 12
 context line 13
diff --git a/old.txt b/old.txt
deleted file mode 100644
--- a/old.txt
+++ /dev/null
@@ -1,2 +0,0 @@
-gone
-gone too
"""

PR = {"headRefOid": "9e688d8ad98633d88c39db8c845ecc905fba38cb"}


def finding(path: str = "app/Foo.php", line: int = 11, severity: str = "must-fix", **extra) -> dict:
    return {"id": "F1", "path": path, "line": line, "severity": severity, "pre_existing": False,
            "title": "Totals skip refunds", "body": "Subtract refunds before summing.", **extra}


class CommentableLines(unittest.TestCase):
    def test_added_and_context_lines_count_removed_lines_do_not(self):
        self.assertEqual(commentable_lines(DIFF), {"app/Foo.php": {10, 11, 12, 13}})

    def test_deleted_file_has_no_commentable_lines(self):
        self.assertNotIn("old.txt", commentable_lines(DIFF))

    def test_empty_diff(self):
        self.assertEqual(commentable_lines(""), {})


class SplitFindings(unittest.TestCase):
    def test_findings_on_diff_lines_go_inline_the_rest_go_outside(self):
        on_line, off_line, other_file = finding(line=12), finding(line=50), finding(path="app/Bar.php")
        inline, outside = split_findings([on_line, off_line, other_file], DIFF)
        self.assertEqual(inline, [on_line])
        self.assertEqual(outside, [off_line, other_file])


class CommentBody(unittest.TestCase):
    def test_headline_and_plain_severity(self):
        body = comment_body(finding())
        self.assertTrue(body.startswith("**Totals skip refunds** _(Must fix)_"))
        self.assertTrue(body.endswith("Subtract refunds before summing."))

    def test_pre_existing_is_said_in_the_tag(self):
        self.assertIn("_(Small thing, optional, was already there before this PR)_",
                      comment_body(finding(severity="minor", pre_existing=True)))

    def test_unknown_severity_is_shown_as_is(self):
        self.assertIn("_(blocker)_", comment_body(finding(severity="blocker")))


class ReplyBody(unittest.TestCase):
    def test_verdict_in_plain_words_then_the_reply(self):
        self.assertEqual(reply_body("addressed", "Done at a.py:3."), "**Fixed**\n\nDone at a.py:3.")
        self.assertTrue(reply_body("needs_human", "x").startswith("**Needs a person to decide**"))

    def test_no_ai_label(self):
        self.assertNotIn("AI help", reply_body("not_addressed", "Still missing."))


class ReviewPayload(unittest.TestCase):
    def test_inline_findings_become_line_comments_and_the_body_is_only_the_marker(self):
        payload = review_payload(PR, 1, [finding()], [])
        self.assertEqual(payload["event"], "COMMENT")
        self.assertEqual(payload["commit_id"], PR["headRefOid"])
        self.assertEqual(payload["comments"], [
            {"path": "app/Foo.php", "line": 11, "side": "RIGHT", "body": comment_body(finding())},
        ])
        self.assertEqual(payload["body"], f"<!-- auto-review sha={PR['headRefOid']} round=1 -->")

    def test_no_round_header(self):
        body = review_payload(PR, 2, [finding()], [], note="Not approving yet: checks.")["body"]
        self.assertNotIn("round of review", body)

    def test_note_and_outside_findings_are_visible(self):
        body = review_payload(PR, 2, [], [finding(line=50)], note="Not approving yet: checks.")["body"]
        self.assertTrue(body.startswith("Not approving yet: checks."))
        self.assertIn("- `app/Foo.php:50`: **Totals skip refunds**", body)

    def test_marker_round_trips_through_the_regex_the_next_run_reads(self):
        body = review_payload(PR, 3, [finding()], [])["body"]
        match = MARKER_RE.search(body)
        self.assertEqual((match.group(1), match.group(2)), (PR["headRefOid"], "3"))


class Approval(unittest.TestCase):
    def test_note_then_marker(self):
        payload = approval(PR, 2, "Every comment has been handled.")
        self.assertEqual(payload["event"], "APPROVE")
        self.assertTrue(payload["body"].startswith("Every comment has been handled."))
        self.assertEqual(MARKER_RE.search(payload["body"]).group(2), "2")


class PrivateNotes(unittest.TestCase):
    def test_summary_coverage_and_release_steps(self):
        notes = private_notes({
            "summary": "Adds refund totals.",
            "ticket_coverage": [{"requirement": "Requirement 1 (totals)", "status": "Done", "note": "See Foo.php."}],
            "before_release": "  Run the backfill.  ",
        })
        self.assertEqual(notes, "Adds refund totals.\n- Requirement 1 (totals): Done. See Foo.php.\nBefore release: Run the backfill.")

    def test_empty_parts_are_left_out(self):
        self.assertEqual(private_notes({"summary": "", "ticket_coverage": [], "before_release": ""}), "")


if __name__ == "__main__":
    unittest.main()
