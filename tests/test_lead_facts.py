"""Tests for lead/facts.py. Run: python3 -m unittest tests/test_lead_facts.py

Spec 001, evals E2 (one JSON summary per item) and E3 (an empty or unreadable
board is an error, never "nothing to do").
"""

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lead"))
import facts  # noqa: E402


def issue_item(repo, number, title, status="Todo"):
    return {
        "id": f"PVTI_{repo}_{number}",
        "title": title,
        "status": status,
        "repository": f"https://github.com/{repo}",
        "content": {
            "type": "Issue",
            "number": number,
            "title": title,
            "repository": repo,
            "url": f"https://github.com/{repo}/issues/{number}",
        },
    }


def draft_item(title, status="Todo"):
    return {"id": f"PVTI_draft_{title}", "title": title, "status": status,
            "content": {"type": "DraftIssue", "title": title, "body": ""}}


def pr(number, closes, state="OPEN", checks=None, draft=False, branch="feature"):
    return {
        "number": number,
        "title": f"PR {number}",
        "url": f"https://github.com/o/r/pull/{number}",
        "state": state,
        "isDraft": draft,
        "headRefName": branch,
        "closingIssuesReferences": [{"number": n} for n in closes],
        "statusCheckRollup": checks or [],
    }


def check_run(conclusion, status="COMPLETED"):
    return {"__typename": "CheckRun", "name": "ci", "status": status, "conclusion": conclusion}


def status_context(state):
    return {"__typename": "StatusContext", "context": "deploy", "state": state}


BOARD = {
    "items": [
        issue_item("o/r", 1, "First", status="Build"),
        issue_item("o/r", 2, "Second"),
        issue_item("o/other", 7, "Elsewhere", status="Spec"),
        draft_item("A note to self"),
    ],
    "totalCount": 4,
}


class SummarizeTest(unittest.TestCase):
    def summarize(self, board=BOARD, prs=None, states=None):
        return facts.summarize(
            board,
            prs_by_repo=prs or {},
            issue_states_by_repo=states or {},
        )

    def test_one_summary_per_item_in_board_order(self):
        items = self.summarize()["items"]
        self.assertEqual([i["title"] for i in items], ["First", "Second", "Elsewhere", "A note to self"])

    def test_issue_fields(self):
        first = self.summarize(states={"o/r": {1: "OPEN"}})["items"][0]
        self.assertEqual(first["repo"], "o/r")
        self.assertEqual(first["number"], 1)
        self.assertEqual(first["stage"], "Build")
        self.assertEqual(first["state"], "OPEN")
        self.assertEqual(first["url"], "https://github.com/o/r/issues/1")
        self.assertIsNone(first["pr"])

    def test_draft_item_has_no_repo_and_no_pr(self):
        note = self.summarize()["items"][3]
        self.assertEqual(note["kind"], "draft")
        self.assertIsNone(note["repo"])
        self.assertIsNone(note["number"])
        self.assertIsNone(note["pr"])

    def test_missing_stage_is_none_not_a_guess(self):
        board = {"items": [{**issue_item("o/r", 1, "No status"), "status": None}], "totalCount": 1}
        self.assertIsNone(self.summarize(board=board)["items"][0]["stage"])

    def test_pr_linked_through_closing_reference(self):
        prs = {"o/r": [pr(10, closes=[1], branch="first")]}
        first = self.summarize(prs=prs)["items"][0]
        self.assertEqual(first["pr"]["number"], 10)
        self.assertEqual(first["pr"]["branch"], "first")
        self.assertEqual(first["pr"]["state"], "OPEN")

    def test_pr_in_another_repo_does_not_link(self):
        prs = {"o/other": [pr(10, closes=[1])]}
        self.assertIsNone(self.summarize(prs=prs)["items"][0]["pr"])

    def test_open_pr_preferred_over_newer_closed_one(self):
        prs = {"o/r": [pr(12, closes=[1], state="CLOSED"), pr(11, closes=[1], state="OPEN")]}
        self.assertEqual(self.summarize(prs=prs)["items"][0]["pr"]["number"], 11)

    def test_newest_pr_wins_when_none_open(self):
        prs = {"o/r": [pr(11, closes=[1], state="MERGED"), pr(12, closes=[1], state="CLOSED")]}
        self.assertEqual(self.summarize(prs=prs)["items"][0]["pr"]["number"], 12)

    def test_counts_by_stage(self):
        self.assertEqual(self.summarize()["counts"], {"Build": 1, "Todo": 2, "Spec": 1})


class ChecksTest(unittest.TestCase):
    def test_no_checks_is_none(self):
        self.assertEqual(facts.ci_result([]), "none")

    def test_all_green_is_pass(self):
        self.assertEqual(facts.ci_result([check_run("SUCCESS"), status_context("SUCCESS")]), "pass")

    def test_skipped_and_neutral_count_as_pass(self):
        self.assertEqual(facts.ci_result([check_run("SUCCESS"), check_run("SKIPPED"), check_run("NEUTRAL")]), "pass")

    def test_any_failure_is_fail_even_if_others_pending(self):
        checks = [check_run("SUCCESS"), check_run("FAILURE"), check_run(None, status="IN_PROGRESS")]
        self.assertEqual(facts.ci_result(checks), "fail")

    def test_failing_status_context_is_fail(self):
        self.assertEqual(facts.ci_result([status_context("ERROR")]), "fail")

    def test_running_check_is_pending(self):
        self.assertEqual(facts.ci_result([check_run("SUCCESS"), check_run(None, status="QUEUED")]), "pending")

    def test_pending_status_context_is_pending(self):
        self.assertEqual(facts.ci_result([status_context("PENDING")]), "pending")

    def test_unknown_conclusion_is_fail_not_pass(self):
        # Fail closed: a result we don't recognise must never read as green.
        self.assertEqual(facts.ci_result([check_run("SOMETHING_NEW")]), "fail")

    def test_ci_result_reaches_the_item(self):
        prs = {"o/r": [pr(10, closes=[1], checks=[check_run("FAILURE")])]}
        first = facts.summarize(BOARD, prs_by_repo=prs, issue_states_by_repo={})["items"][0]
        self.assertEqual(first["pr"]["ci"], "fail")


class EmptyBoardTest(unittest.TestCase):
    """E3: an empty or unreadable board is an error, never 'nothing to do'."""

    def test_empty_board_is_an_error(self):
        with self.assertRaises(facts.FactsError):
            facts.summarize({"items": [], "totalCount": 0}, prs_by_repo={}, issue_states_by_repo={})

    def test_empty_unreadable_board_is_an_error(self):
        for broken in (None, {}, {"items": None}, {"items": "nope"}, []):
            with self.subTest(board=broken), self.assertRaises(facts.FactsError):
                facts.summarize(broken, prs_by_repo={}, issue_states_by_repo={})

    def test_empty_truncated_board_is_an_error(self):
        # More items exist than were read: a partial list would hide work.
        board = {"items": [issue_item("o/r", 1, "Only one read")], "totalCount": 30}
        with self.assertRaises(facts.FactsError):
            facts.summarize(board, prs_by_repo={}, issue_states_by_repo={})

    def test_empty_control_board_with_items_reads_fine(self):
        # Control: the same code path accepts a real board, so the errors above
        # come from the emptiness, not from a reader that rejects everything.
        result = facts.summarize(BOARD, prs_by_repo={}, issue_states_by_repo={})
        self.assertEqual(len(result["items"]), 4)

    def test_empty_board_cli_exits_2_with_a_message(self):
        def fake_gh(args):
            if args[:2] == ["project", "item-list"]:
                return {"items": [], "totalCount": 0}
            raise AssertionError(f"unexpected gh call {args}")

        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = facts.main(["--owner", "o", "--project", "1"], gh=fake_gh)
        self.assertEqual(code, 2)
        self.assertIn("empty", err.getvalue().lower())

    def test_empty_control_cli_prints_json_for_a_real_board(self):
        def fake_gh(args):
            if args[:2] == ["project", "item-list"]:
                return BOARD
            if args[:2] == ["pr", "list"]:
                return [pr(10, closes=[1], checks=[check_run("SUCCESS")])] if "o/r" in args else []
            if args[:2] == ["issue", "list"]:
                return [{"number": 1, "state": "OPEN"}, {"number": 2, "state": "CLOSED"}] if "o/r" in args else []
            raise AssertionError(f"unexpected gh call {args}")

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = facts.main(["--owner", "o", "--project", "1"], gh=fake_gh)
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["items"][0]["pr"]["ci"], "pass")
        self.assertEqual(data["items"][1]["state"], "CLOSED")

    def test_empty_gh_failure_exits_2(self):
        def broken_gh(args):
            raise facts.FactsError("gh: not logged in")

        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = facts.main(["--owner", "o", "--project", "1"], gh=broken_gh)
        self.assertEqual(code, 2)
        self.assertIn("not logged in", err.getvalue())


if __name__ == "__main__":
    unittest.main()
