"""Tests for lead/move.py. Run: python3 -m unittest tests/test_lead_move.py

Spec 001, eval E5: the board refuses to move an item to Review or Done while
its evals are red.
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
import move  # noqa: E402
import state  # noqa: E402

STAGE_OPTIONS = [{"id": f"opt-{name}", "name": name} for name in move.STAGES]


def check(conclusion, status="COMPLETED"):
    return {"__typename": "CheckRun", "name": "evals", "status": status, "conclusion": conclusion}


GREEN, RED, RUNNING = [check("SUCCESS")], [check("FAILURE")], [check(None, status="IN_PROGRESS")]


class FakeGh:
    """Stand-in for `gh`, holding one board with issue o/r#12."""

    def __init__(self, stage="Build", pr_state=None, checks=None, options=STAGE_OPTIONS, issue_state="OPEN", labels=()):
        self.issue_state = issue_state
        self.labels = list(labels)
        self.stage = stage
        self.pr_state = pr_state  # None means no PR
        self.checks = checks if checks is not None else GREEN
        self.options = options
        self.edits = []

    def __call__(self, args):
        if args[:2] == ["project", "item-list"]:
            return {"items": [{
                "id": "PVTI_12", "title": "Twelve", "status": self.stage, "labels": self.labels,
                "content": {"type": "Issue", "number": 12, "title": "Twelve", "repository": "o/r",
                            "url": "https://github.com/o/r/issues/12"},
            }], "totalCount": 1}
        if args[:2] == ["pr", "list"]:
            if self.pr_state is None:
                return []
            return [{"number": 7, "title": "PR", "url": "u", "state": self.pr_state, "isDraft": False,
                     "headRefName": "feature", "closingIssuesReferences": [{"number": 12}],
                     "statusCheckRollup": self.checks}]
        if args[:2] == ["issue", "list"]:
            return [{"number": 12, "state": self.issue_state}]
        if args[:2] == ["project", "view"]:
            return {"id": "PVT_project"}
        if args[:2] == ["project", "field-list"]:
            return {"fields": [{"id": "FIELD_status", "name": "Status", "type": "ProjectV2SingleSelectField",
                                "options": self.options}]}
        if args[:2] == ["project", "item-edit"]:
            self.edits.append(args)
            return {}
        raise AssertionError(f"unexpected gh call {args}")


class MoveTestCase(unittest.TestCase):
    def setUp(self):
        home = tempfile.mkdtemp(prefix="harness-home-")
        patcher = mock.patch.dict(os.environ, {"HARNESS_HOME": home})
        patcher.start()
        self.addCleanup(patcher.stop)

    def move(self, to, gh):
        return move.move("me", "1", "o/r#12", to, gh=gh)

    def assert_moved(self, result, gh, to):
        self.assertEqual(result["outcome"], "moved", result["reasons"])
        self.assertEqual(len(gh.edits), 1)
        self.assertIn(f"opt-{to}", gh.edits[0])

    def assert_refused(self, result, gh, mentions):
        self.assertEqual(result["outcome"], "refused")
        self.assertEqual(gh.edits, [], "a refused move must never touch the board")
        self.assertTrue(any(mentions in r for r in result["reasons"]), result["reasons"])


class GateTest(MoveTestCase):
    """E5: no Review or Done while evals are red."""

    def test_review_refused_with_red_ci(self):
        gh = FakeGh(pr_state="OPEN", checks=RED)
        self.assert_refused(self.move("Review", gh), gh, "red")

    def test_review_refused_with_no_ci(self):
        gh = FakeGh(pr_state="OPEN", checks=[])
        self.assert_refused(self.move("Review", gh), gh, "no CI")

    def test_review_refused_while_ci_runs(self):
        gh = FakeGh(pr_state="OPEN", checks=RUNNING)
        self.assert_refused(self.move("Review", gh), gh, "running")

    def test_review_refused_without_a_pr(self):
        gh = FakeGh(pr_state=None)
        self.assert_refused(self.move("Review", gh), gh, "no PR")

    def test_done_refused_with_red_ci_even_if_merged(self):
        gh = FakeGh(stage="Review", pr_state="MERGED", checks=RED)
        self.assert_refused(self.move("Done", gh), gh, "red")

    def test_done_refused_until_a_person_merges(self):
        gh = FakeGh(stage="Review", pr_state="OPEN", checks=GREEN)
        self.assert_refused(self.move("Done", gh), gh, "merged")

    def test_control_review_moves_when_ci_is_green(self):
        # Control: the same item with green CI does move, so the refusals above
        # come from the gate, not from a mover that refuses everything.
        gh = FakeGh(pr_state="OPEN", checks=GREEN)
        self.assert_moved(self.move("Review", gh), gh, "Review")

    def test_control_done_moves_when_merged_and_green(self):
        gh = FakeGh(stage="Review", pr_state="MERGED", checks=GREEN)
        self.assert_moved(self.move("Done", gh), gh, "Done")


class NoCodeTest(MoveTestCase):
    """Work with no PR (a settings change, say) reaches Done only when a person
    closed the issue and it carries the no-code label."""

    def test_closed_no_code_item_reaches_done_without_a_pr(self):
        gh = FakeGh(stage="Idea", pr_state=None, issue_state="CLOSED", labels=["no-code"])
        self.assert_moved(self.move("Done", gh), gh, "Done")

    def test_open_no_code_item_is_refused(self):
        gh = FakeGh(stage="Idea", pr_state=None, issue_state="OPEN", labels=["no-code"])
        self.assert_refused(self.move("Done", gh), gh, "closed")

    def test_closed_item_without_the_label_still_needs_a_pr(self):
        gh = FakeGh(stage="Idea", pr_state=None, issue_state="CLOSED", labels=[])
        self.assert_refused(self.move("Done", gh), gh, "no PR")

    def test_no_code_label_never_skips_red_ci_on_a_real_pr(self):
        gh = FakeGh(stage="Review", pr_state="MERGED", checks=RED, issue_state="CLOSED", labels=["no-code"])
        self.assert_refused(self.move("Done", gh), gh, "red")

    def test_no_code_never_reaches_review(self):
        gh = FakeGh(stage="Idea", pr_state=None, issue_state="CLOSED", labels=["no-code"])
        self.assert_refused(self.move("Review", gh), gh, "no PR")


class OtherMovesTest(MoveTestCase):
    def test_early_stages_need_no_pr(self):
        gh = FakeGh(stage="Idea", pr_state=None)
        self.assert_moved(self.move("Spec", gh), gh, "Spec")

    def test_moving_back_is_always_allowed(self):
        gh = FakeGh(stage="Review", pr_state="OPEN", checks=RED)
        self.assert_moved(self.move("Build", gh), gh, "Build")

    def test_board_edit_asks_gh_for_json(self):
        # Every gh call is parsed as JSON; without --format json, item-edit
        # prints plain text and the move lands on the board but never in the log.
        gh = FakeGh(stage="Idea", pr_state=None)
        self.move("Spec", gh)
        self.assertEqual(gh.edits[0][-2:], ["--format", "json"])

    def test_same_stage_is_unchanged(self):
        gh = FakeGh(stage="Build")
        result = self.move("Build", gh)
        self.assertEqual(result["outcome"], "unchanged")
        self.assertEqual(gh.edits, [])

    def test_unknown_stage_is_refused(self):
        with self.assertRaises(move.MoveError):
            self.move("Shipped", FakeGh())

    def test_unknown_item_is_an_error(self):
        with self.assertRaises(move.MoveError):
            move.move("me", "1", "o/r#99", "Spec", gh=FakeGh())

    def test_board_without_the_stage_option_is_an_error(self):
        gh = FakeGh(stage="Idea", options=[o for o in STAGE_OPTIONS if o["name"] != "Spec"])
        with self.assertRaises(move.MoveError):
            self.move("Spec", gh)
        self.assertEqual(gh.edits, [])

    def test_a_move_is_logged_in_the_item_file(self):
        gh = FakeGh(stage="Idea", pr_state=None)
        self.move("Spec", gh)
        item = state.read_item("o--r--12")
        self.assertEqual(item["fields"]["stage"], "Spec")
        self.assertIn("Idea → Spec", item["log"][-1]["text"])

    def test_a_refusal_is_logged_too(self):
        gh = FakeGh(pr_state="OPEN", checks=RED)
        self.move("Review", gh)
        self.assertIn("refused", state.read_item("o--r--12")["log"][-1]["text"])


class CliTest(MoveTestCase):
    def run_cli(self, to, gh):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return move.main(["--owner", "me", "--project", "1", "o/r#12", to], gh=gh)

    def test_exit_codes(self):
        self.assertEqual(self.run_cli("Review", FakeGh(pr_state="OPEN", checks=GREEN)), 0)
        self.assertEqual(self.run_cli("Review", FakeGh(pr_state="OPEN", checks=RED)), 1)
        self.assertEqual(self.run_cli("Shipped", FakeGh()), 2)


if __name__ == "__main__":
    unittest.main()
