"""Tests for autoreview/github.py, with `gh` faked: retries, paginated JSON, large diffs and filters.

Run from the repo root: python3 -m unittest tests.test_github
"""

from __future__ import annotations

import json
import unittest
from unittest import mock

from autoreview import config, github
from autoreview.config import CONFIG

TIMEOUT = RuntimeError("gh pr view 1… exited 1: read tcp 192.168.1.21:61134: read: operation timed out")
NOT_FOUND = RuntimeError("gh api repos/o/r… exited 1: HTTP 404: Not Found")
TOO_LARGE = RuntimeError("gh pr diff 52… exited 1: could not find pull request diff: HTTP 406: "
                         "Sorry, the diff exceeded the maximum number of lines (20000)")


class FakeGh:
    """Stands in for util.run: returns the given results in order (raising the exceptions) and
    records every call."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls: list[tuple[list[str], str | None]] = []

    def __call__(self, args, input=None):
        self.calls.append((args, input))
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class GhTestCase(unittest.TestCase):
    """Fakes gh, and skips the retry pauses and log lines."""

    def fake(self, *results) -> FakeGh:
        fake = FakeGh(*results)
        for name, value in (("run", fake), ("log", lambda msg: None)):
            patcher = mock.patch.object(github, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        sleep = mock.patch.object(github.time, "sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)
        return fake


class Retries(GhTestCase):
    def test_read_is_retried_after_network_blips(self):
        fake = self.fake(TIMEOUT, TIMEOUT, "ok")
        self.assertEqual(github.gh(["pr", "view", "1"]), "ok")
        self.assertEqual(len(fake.calls), 3)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], list(github.RETRY_DELAYS_S))

    def test_read_gives_up_after_the_last_retry(self):
        fake = self.fake(TIMEOUT, TIMEOUT, TIMEOUT)
        with self.assertRaises(RuntimeError):
            github.gh(["pr", "view", "1"])
        self.assertEqual(len(fake.calls), 3)

    def test_other_errors_are_not_retried(self):
        fake = self.fake(NOT_FOUND)
        with self.assertRaises(RuntimeError):
            github.gh(["api", "repos/o/r"])
        self.assertEqual(len(fake.calls), 1)

    def test_writes_are_never_retried(self):
        fake = self.fake(TIMEOUT)
        with self.assertRaises(RuntimeError):
            github.gh_api("repos/o/r/pulls/1/reviews", method="POST", body={"event": "COMMENT"})
        self.assertEqual(len(fake.calls), 1)

    def test_graphql_queries_retry_and_mutations_do_not(self):
        fake = self.fake(TIMEOUT, '{"data": {"ok": true}}')
        self.assertEqual(github.graphql("query { viewer { login } }"), {"ok": True})
        self.assertEqual(len(fake.calls), 2)

        fake = self.fake(TIMEOUT)
        with self.assertRaises(RuntimeError):
            github.resolve_thread("PRRT_1")
        self.assertEqual(len(fake.calls), 1)


class GhApi(GhTestCase):
    def test_post_sends_the_body_as_json_input(self):
        fake = self.fake('{"html_url": "https://github.com/o/r/pull/1#review"}')
        url = github.post_review("o/r", 1, {"event": "COMMENT", "body": "x"})
        self.assertEqual(url, "https://github.com/o/r/pull/1#review")
        args, input = fake.calls[0]
        self.assertEqual(args[:4], ["gh", "api", "-X", "POST"])
        self.assertEqual(json.loads(input), {"event": "COMMENT", "body": "x"})

    def test_paginated_pages_are_joined(self):
        self.fake('[{"id": 1}, {"id": 2}]\n[{"id": 3}]\n')
        self.assertEqual(github.gh_api("repos/o/r/pulls/1/reviews", paginate=True), [{"id": 1}, {"id": 2}, {"id": 3}])

    def test_brackets_inside_text_dont_split_pages(self):
        # dating-backend#1302: a review body with "[MULTIPART] [VCP-1]" broke splitting on "][".
        page1 = json.dumps([{"body": "[MULTIPART] [VCP-1] fix"}])
        page2 = json.dumps([{"body": "end ]["}])
        self.fake(page1 + page2)
        self.assertEqual(github.gh_api("x", paginate=True), [{"body": "[MULTIPART] [VCP-1] fix"}, {"body": "end ]["}])

    def test_empty_output_is_none(self):
        self.fake("  \n")
        self.assertIsNone(github.gh_api("x"))


class PrDiff(GhTestCase):
    def test_diff_over_the_line_limit_raises_diff_too_large(self):
        self.fake(TOO_LARGE)
        with self.assertRaises(github.DiffTooLarge):
            github.pr_diff("geekeeasia/data-labelling", 52)

    def test_other_diff_errors_stay_plain_errors(self):
        self.fake(NOT_FOUND)
        with self.assertRaises(RuntimeError) as caught:
            github.pr_diff("o/r", 1)
        self.assertNotIsInstance(caught.exception, github.DiffTooLarge)


class Filters(GhTestCase):
    def setUp(self):
        for patcher in (mock.patch.dict(CONFIG, {"repos": ["o/watched"]}), mock.patch.object(config, "ME", "me")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_candidates_keep_open_prs_by_others_in_watched_repos_once(self):
        def pr(repo, number, draft=False, author="dev"):
            return {"repository": {"nameWithOwner": repo}, "number": number, "isDraft": draft, "author": {"login": author}}

        requested = [pr("o/watched", 1), pr("o/other", 2), pr("o/watched", 3, draft=True)]
        reviewed = [pr("o/watched", 1), pr("o/watched", 4, author="me"), pr("o/watched", 5)]
        self.fake(json.dumps(requested), json.dumps(reviewed))
        self.assertEqual(github.candidates(), ["o/watched#1", "o/watched#5"])

    def test_my_reviews_skip_other_reviewers_and_pending_drafts(self):
        reviews = [
            {"id": 1, "user": {"login": "me"}, "state": "COMMENTED"},
            {"id": 2, "user": {"login": "someone"}, "state": "APPROVED"},
            {"id": 3, "user": {"login": "me"}, "state": "PENDING"},
        ]
        self.fake(json.dumps(reviews))
        self.assertEqual([r["id"] for r in github.my_reviews("o/watched", 1)], [1])


if __name__ == "__main__":
    unittest.main()
