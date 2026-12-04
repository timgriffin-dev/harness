"""Tests for lead/merge.py. Run: python3 -m unittest tests/test_lead_merge.py

Spec 001, eval E9: the merge script refuses a PR with red, running or missing
CI, a draft, a conflict, or one that doesn't close the item, and never calls
merge when it refuses. Control: a green, mergeable PR merges and its item
moves to Done.
"""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lead"))
import merge  # noqa: E402
import move  # noqa: E402
import state  # noqa: E402


def check(conclusion, status="COMPLETED"):
    return {"__typename": "CheckRun", "name": "evals", "status": status, "conclusion": conclusion}


GREEN, RED, RUNNING = [check("SUCCESS")], [check("FAILURE")], [check(None, status="IN_PROGRESS")]


class FakeGh:
    """Stand-in for `gh`: one board with o/r#12, optionally closed by PR #7."""

    def __init__(self, has_pr=True, pr_state="OPEN", checks=None, draft=False, mergeable="MERGEABLE",
                 closes=(12,), api_merged=True):
        self.has_pr = has_pr
        self.pr_state = pr_state
        self.checks = GREEN if checks is None else checks
        self.draft = draft
        self.mergeable = mergeable
        self.closes = closes
        self.api_merged = api_merged
        self.stage = "Review"
        self.merges = []
        self.edits = []

    def pr(self):
        return {"number": 7, "title": "PR", "url": "u", "state": self.pr_state, "isDraft": self.draft,
                "headRefName": "feature", "headRefOid": "abc123", "mergeable": self.mergeable,
                "closingIssuesReferences": [{"number": n} for n in self.closes],
                "statusCheckRollup": self.checks}

    def __call__(self, args):
        if args[:2] == ["project", "item-list"]:
            return {"items": [{"id": "PVTI_12", "title": "Twelve", "status": self.stage,
                               "content": {"type": "Issue", "number": 12, "title": "Twelve",
                                           "repository": "o/r", "url": "x"}}], "totalCount": 1}
        if args[:2] == ["pr", "list"]:
            return [self.pr()] if self.has_pr else []
        if args[:2] == ["issue", "list"]:
            return [{"number": 12, "state": "OPEN"}]
        if args[:2] == ["pr", "view"]:
            return self.pr()
        if args[0] == "api" and args[-1].endswith("/merge") or (args[0] == "api" and "PUT" in args):
            self.merges.append(args)
            if self.api_merged:
                self.pr_state = "MERGED"
            return {"merged": self.api_merged, "message": "ok" if self.api_merged else "Head branch was modified"}
        if args[:2] == ["project", "view"]:
            return {"id": "PVT"}
        if args[:2] == ["project", "field-list"]:
            return {"fields": [{"id": "F", "name": "Status",
                                "options": [{"id": f"opt-{s}", "name": s} for s in move.STAGES]}]}
        if args[:2] == ["project", "item-edit"]:
            self.edits.append(args)
            self.stage = args[args.index("--single-select-option-id") + 1].removeprefix("opt-")
            return {}
        raise AssertionError(f"unexpected gh call {args}")


class MergeTestCase(unittest.TestCase):
    def setUp(self):
        home = tempfile.mkdtemp(prefix="harness-home-")
        patcher = mock.patch.dict(os.environ, {"HARNESS_HOME": home})
        patcher.start()
        self.addCleanup(patcher.stop)

    def merge(self, gh):
        return merge.merge("me", "1", "o/r#12", gh=gh)

    def assert_refused(self, gh, mentions):
        result = self.merge(gh)
        self.assertEqual(result["outcome"], "refused")
        self.assertEqual(gh.merges, [], "a refused merge must never call merge")
        self.assertEqual(gh.edits, [], "a refused merge must never touch the board")
        self.assertTrue(any(mentions in r for r in result["reasons"]), result["reasons"])


class RefuseTest(MergeTestCase):
    """E9: every unsafe case is refused before merge is called."""

    def test_red_ci(self):
        self.assert_refused(FakeGh(checks=RED), "red")

    def test_ci_still_running(self):
        self.assert_refused(FakeGh(checks=RUNNING), "running")

    def test_no_ci(self):
        self.assert_refused(FakeGh(checks=[]), "no CI")

    def test_draft(self):
        self.assert_refused(FakeGh(draft=True), "draft")

    def test_conflict(self):
        self.assert_refused(FakeGh(mergeable="CONFLICTING"), "conflict")

    def test_github_still_checking_mergeability(self):
        self.assert_refused(FakeGh(mergeable="UNKNOWN"), "still checking")

    def test_pr_does_not_close_the_item(self):
        self.assert_refused(FakeGh(closes=(3,)), "close")

    def test_no_pr(self):
        self.assert_refused(FakeGh(has_pr=False), "no PR")

    def test_already_merged(self):
        self.assert_refused(FakeGh(pr_state="MERGED"), "already merged")

    def test_closed(self):
        self.assert_refused(FakeGh(pr_state="CLOSED"), "closed")

    def test_every_reason_is_listed(self):
        result = self.merge(FakeGh(checks=RED, draft=True, mergeable="CONFLICTING"))
        self.assertGreaterEqual(len(result["reasons"]), 3)


class MergeTest(MergeTestCase):
    def test_control_green_mergeable_pr_merges_and_moves_to_done(self):
        # Control: the same PR, green and mergeable, does merge, so the
        # refusals above come from the gate, not from a script that never merges.
        gh = FakeGh()
        result = self.merge(gh)
        self.assertEqual(result["outcome"], "merged", result["reasons"])
        self.assertEqual(len(gh.merges), 1)
        self.assertEqual(gh.stage, "Done")

    def test_merges_exactly_the_commit_ci_checked(self):
        # If someone pushes after CI ran, GitHub refuses the merge instead of
        # merging code no eval has seen.
        gh = FakeGh()
        self.merge(gh)
        self.assertIn("sha=abc123", gh.merges[0])

    def test_github_refusing_the_merge_is_an_error(self):
        gh = FakeGh(api_merged=False)
        with self.assertRaises(merge.MergeError):
            self.merge(gh)
        self.assertEqual(gh.edits, [])

    def test_merge_and_refusal_are_logged(self):
        self.merge(FakeGh(checks=RED))
        self.merge(FakeGh())
        log = [e["text"] for e in state.read_item("o--r--12")["log"]]
        self.assertTrue(any("merge refused" in t for t in log), log)
        self.assertTrue(any("merged PR #7" in t for t in log), log)


class CliTest(MergeTestCase):
    def run_cli(self, gh, ref="o/r#12"):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return merge.main(["--owner", "me", "--project", "1", ref], gh=gh)

    def test_exit_codes(self):
        self.assertEqual(self.run_cli(FakeGh()), 0)
        self.assertEqual(self.run_cli(FakeGh(checks=RED)), 1)
        self.assertEqual(self.run_cli(FakeGh(), ref="not-an-item"), 2)


if __name__ == "__main__":
    unittest.main()
