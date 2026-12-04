"""Tests for lead/brief.py. Run: python3 -m unittest tests/test_lead_brief.py

Spec 001, eval E10: brief reports what changed since the last saved brief and
what needs attention, from fresh GitHub facts, and never saves unless asked.
"""

import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lead"))
import brief  # noqa: E402


def item(number, stage="Idea", state="OPEN", pr=None, labels=(), title=None):
    return {"board_item_id": f"PVTI_{number}", "kind": "issue", "repo": "o/r", "number": number,
            "title": title or f"Item {number}", "url": "u", "stage": stage, "labels": list(labels),
            "state": state, "pr": pr}


def pr(number=7, state="OPEN", ci="pass"):
    return {"number": number, "url": "u", "state": state, "draft": False, "branch": "b", "ci": ci}


def facts(*items, at="2026-12-04T10:00:00+00:00"):
    return {"project": "o/1", "fetched_at": at, "counts": {}, "items": list(items)}


class ChangesTest(unittest.TestCase):
    def changes(self, before, after):
        return brief.build(after, before)["changes"]

    def test_first_brief_has_no_changes_and_no_since(self):
        result = brief.build(facts(item(1)), None)
        self.assertEqual(result["changes"], [])
        self.assertIsNone(result["since"])

    def test_since_is_the_previous_fetch_time(self):
        self.assertEqual(brief.build(facts(item(1)), facts(item(1), at="T0"))["since"], "T0")

    def test_nothing_changed(self):
        self.assertEqual(self.changes(facts(item(1)), facts(item(1))), [])

    def test_stage_change(self):
        self.assertEqual(self.changes(facts(item(1, "Spec")), facts(item(1, "Build"))), ["o/r#1 moved Spec → Build"])

    def test_new_and_removed_items(self):
        changes = self.changes(facts(item(1)), facts(item(2)))
        self.assertIn("o/r#2 added: Item 2 (Idea)", changes)
        self.assertIn("o/r#1 left the board", changes)

    def test_pr_opened_merged_and_ci(self):
        self.assertEqual(self.changes(facts(item(1)), facts(item(1, pr=pr()))), ["o/r#1 PR #7 opened"])
        self.assertEqual(self.changes(facts(item(1, pr=pr())), facts(item(1, pr=pr(state="MERGED")))),
                         ["o/r#1 PR #7 OPEN → MERGED"])
        self.assertEqual(self.changes(facts(item(1, pr=pr(ci="pending"))), facts(item(1, pr=pr(ci="fail")))),
                         ["o/r#1 PR #7 CI pending → fail"])

    def test_issue_closed(self):
        self.assertEqual(self.changes(facts(item(1)), facts(item(1, state="CLOSED"))), ["o/r#1 issue OPEN → CLOSED"])

    def test_draft_items_are_tracked_by_title(self):
        draft = {"board_item_id": "D", "kind": "draft", "repo": None, "number": None, "title": "Note",
                 "url": None, "stage": "Idea", "labels": [], "state": None, "pr": None}
        moved = {**draft, "stage": "Spec"}
        self.assertEqual(self.changes(facts(draft), facts(moved)), ["draft 'Note' moved Idea → Spec"])


class AttentionTest(unittest.TestCase):
    def attention(self, *items):
        return brief.build(facts(*items), None)["attention"]

    def test_green_pr_in_review_waits_for_a_merge_word(self):
        self.assertEqual(self.attention(item(1, "Review", pr=pr())),
                         ["o/r#1: PR #7 is green and in Review; merge on your word"])

    def test_red_ci_on_an_open_pr(self):
        self.assertEqual(self.attention(item(1, "Build", pr=pr(ci="fail"))), ["o/r#1: CI is red on PR #7"])

    def test_closed_issue_not_in_done(self):
        self.assertEqual(self.attention(item(1, "Idea", state="CLOSED")),
                         ["o/r#1: issue is closed but the item is in Idea"])

    def test_item_without_a_stage(self):
        self.assertEqual(self.attention(item(1, stage=None)), ["o/r#1: has no stage on the board"])

    def test_control_quiet_items_need_nothing(self):
        # Control: ordinary items produce no attention lines, so the lines above
        # come from the conditions, not from a brief that flags everything.
        self.assertEqual(self.attention(item(1, "Idea"), item(2, "Build", pr=pr(ci="pending")),
                                        item(3, "Done", state="CLOSED", pr=pr(state="MERGED"))), [])


class CliTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="harness-home-"))
        patcher = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        (self.home / "config.json").write_text(json.dumps({"owner": "o", "project": "1"}))
        self.stage = "Spec"

    def gh(self, args):
        if args[:2] == ["project", "item-list"]:
            return {"items": [{"id": "PVTI_1", "title": "One", "status": self.stage, "labels": [],
                               "content": {"type": "Issue", "number": 1, "title": "One",
                                           "repository": "o/r", "url": "u"}}], "totalCount": 1}
        if args[:2] in (["pr", "list"], ["issue", "list"]):
            return [] if args[0] == "pr" else [{"number": 1, "state": "OPEN"}]
        raise AssertionError(f"unexpected gh call {args}")

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = brief.main(list(argv), gh=self.gh)
        return code, out.getvalue(), err.getvalue()

    def test_save_then_change_then_brief(self):
        self.assertEqual(self.run_cli("--save")[0], 0)
        self.stage = "Build"
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["changes"], ["o/r#1 moved Spec → Build"])

    def test_without_save_the_snapshot_is_left_alone(self):
        self.run_cli("--save")
        before = (self.home / "last-brief.json").read_bytes()
        self.stage = "Build"
        self.run_cli()
        self.assertEqual((self.home / "last-brief.json").read_bytes(), before)

    def test_missing_config_exits_2(self):
        (self.home / "config.json").unlink()
        code, _, err = self.run_cli()
        self.assertEqual(code, 2)
        self.assertIn("config", err)

    def test_empty_board_exits_2(self):
        def empty(args):
            return {"items": [], "totalCount": 0}

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(brief.main([], gh=empty), 2)


if __name__ == "__main__":
    unittest.main()
