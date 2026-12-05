"""Tests for lead/brief.py. Run: python3 -m unittest tests/test_lead_brief.py

Spec 001, eval E10: brief reports what changed since the last saved brief and
what needs attention, from fresh GitHub facts, and never saves unless asked.

Spec 004, eval E5 (LeadStateTest): brief reads norms, then an unread handoff,
then the facts; lists project files; marks the handoff read only on --save.

Spec 005, eval E8 (WriterNoteTest): a plain run also notes when this session
wrote the unread handoff.

Spec 006, eval E5 (GatesTest): brief lists Tim's gates from facts and item
files, with no extra gh calls; E6 (HandoffGatesTest): brief notes a handoff
machine gate that no item file records.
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
import handoff  # noqa: E402
import state  # noqa: E402


def item(number, stage="Idea", state="OPEN", pr=None, labels=(), title=None):
    return {"board_item_id": f"PVTI_{number}", "kind": "issue", "repo": "o/r", "number": number,
            "title": title or f"Item {number}", "url": "u", "stage": stage, "labels": list(labels),
            "state": state, "pr": pr}


def pr(number=7, state="OPEN", ci="pass", head="abc1234def5678"):
    return {"number": number, "url": "u", "state": state, "draft": False, "branch": "b", "ci": ci, "head": head}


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

    def test_green_pr_in_review_without_a_clean_review_is_flagged(self):
        # Spec 006: the old "merge on your word" line is now a merge gate.
        self.assertEqual(self.attention(item(1, "Review", pr=pr())),
                         ["o/r#1: PR #7 is green but has no clean review of abc1234"])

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


class CliTestCase(unittest.TestCase):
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


class CliTest(CliTestCase):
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


GOOD_HANDOFF = """## Sessions in flight
- none

## Open gates
- o/r#1 machine: install on the laptop

## Decisions owed
- none

## What Tim said today
- none

## Warnings
- none

## Next action
- none
"""
HANDOFF = "# Handoff\n\n## Open gates\n- o/r#1 machine: install on the laptop\n"
NORMS = "# Norms\n\n- Only gates reach Tim.\n"


class LeadStateTest(CliTestCase):
    """E5: norms, then an unread handoff, then facts; read marked only on --save."""

    def setUp(self):
        CliTestCase.setUp(self)  # explicit, so WriterNoteTest can share this setUp
        (self.home / "config.json").write_text(json.dumps(
            {"owner": "o", "project": "1", "repos": {"o/r": "~/code/r", "o/s": "~/code/s"}}))
        (self.home / "norms.md").write_text(NORMS)
        (self.home / "handoff.md").write_text(HANDOFF)
        (self.home / "log.md").write_text("# lead log\n\n- 2026-12-05T09:00:00+00:00 handoff written\n")

    def log_texts(self):
        return [line.split(" ", 2)[2] for line in (self.home / "log.md").read_text().splitlines()
                if line.startswith("- ")]

    def brief(self, *argv):
        code, out, _ = self.run_cli(*argv)
        self.assertEqual(code, 0)
        return json.loads(out)

    def test_norms_then_handoff_then_facts(self):
        result = self.brief()
        keys = list(result)
        self.assertLess(keys.index("norms"), keys.index("handoff"))
        self.assertLess(keys.index("handoff"), keys.index("facts"))
        self.assertEqual(result["norms"], NORMS)
        self.assertEqual(result["handoff"], {"written_at": "2026-12-05T09:00:00+00:00", "text": HANDOFF})

    def test_control_facts_still_come_through(self):
        self.run_cli("--save")
        self.stage = "Build"
        result = self.brief()
        self.assertEqual(result["changes"], ["o/r#1 moved Spec → Build"])
        self.assertEqual(result["facts"]["items"][0]["stage"], "Build")

    def test_plain_runs_leave_the_handoff_unread(self):
        self.brief()
        self.assertIsNotNone(self.brief()["handoff"])
        self.assertEqual(self.log_texts(), ["handoff written"])

    def test_save_marks_it_read_once_and_it_is_not_shown_again(self):
        self.assertIsNotNone(self.brief("--save")["handoff"])
        self.assertEqual(self.log_texts(), ["handoff written", "handoff read"])
        self.assertIsNone(self.brief("--save")["handoff"])
        self.assertEqual(self.log_texts(), ["handoff written", "handoff read"])

    def test_failed_run_marks_nothing(self):
        def empty(args):
            return {"items": [], "totalCount": 0}

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(brief.main(["--save"], gh=empty), 2)
        self.assertEqual(self.log_texts(), ["handoff written"])

    def test_missing_norms_is_a_note_not_an_error(self):
        (self.home / "norms.md").unlink()
        result = self.brief()
        self.assertIsNone(result["norms"])
        self.assertTrue(any("norms.md" in note for note in result["notes"]))

    def test_control_present_norms_raise_no_note(self):
        self.assertFalse(any("norms.md" in note for note in self.brief()["notes"]))

    def test_norms_are_never_written(self):
        path = self.home / "norms.md"
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        self.brief()
        self.brief("--save")
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)

    def write_handoff_as(self, session):
        draft = self.home / "draft.md"
        draft.write_text(GOOD_HANDOFF)
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": session}), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(handoff.main(["write", str(draft)]), 0)

    def save_as(self, session):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": session}):
            return self.brief("--save")

    def test_the_writing_session_never_marks_its_own_handoff_read(self):
        # A mid-chat `handoff` must survive this lead's next --save, so it isn't
        # lost if Tim archives without `wrap`.
        self.write_handoff_as("lead-a")
        result = self.save_as("lead-a")
        self.assertIsNotNone(result["handoff"])
        self.assertEqual(self.log_texts()[-1], "handoff written by lead-a")
        self.assertIsNotNone(self.save_as("lead-a")["handoff"])
        self.assertNotIn("handoff read", self.log_texts())

    def test_a_new_session_marks_it_read(self):
        # The normal path: `wrap` writes it, a fresh lead's first --save marks it read.
        self.write_handoff_as("lead-a")
        self.assertIsNotNone(self.save_as("lead-b")["handoff"])
        self.assertEqual(self.log_texts()[-2:], ["handoff written by lead-a", "handoff read"])
        self.assertIsNone(self.save_as("lead-b")["handoff"])

    def test_unknown_current_session_leaves_it_unread_with_a_note(self):
        self.write_handoff_as("lead-a")
        result = self.save_as("")
        self.assertEqual(self.log_texts()[-1], "handoff written by lead-a")
        self.assertTrue(any("handoff" in note for note in result["notes"]))

    def test_projects_lists_configured_repos_with_a_file_without_their_text(self):
        (self.home / "projects").mkdir()
        (self.home / "projects" / "o--r.md").write_text("# o/r\n\n## Goal\n- secret plans\n")
        result = self.brief()
        self.assertEqual(result["projects"], ["o/r"])
        self.assertNotIn("secret plans", json.dumps(result))


class WriterNoteTest(CliTestCase):
    """Spec 005, E8: a plain run (not only --save) says when this session wrote the unread handoff,
    so the skill's first step can skip Picking up."""

    # Same state and helpers as LeadStateTest, without re-running its tests.
    setUp = LeadStateTest.setUp
    log_texts = LeadStateTest.log_texts
    brief = LeadStateTest.brief
    write_handoff_as = LeadStateTest.write_handoff_as
    save_as = LeadStateTest.save_as

    def plain_as(self, session):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": session}):
            return self.brief()

    def wrote_note(self, result):
        return [n for n in result["notes"] if "this session wrote it" in n]

    def test_plain_run_from_the_writing_session_says_so(self):
        self.write_handoff_as("lead-a")
        result = self.plain_as("lead-a")
        self.assertIsNotNone(result["handoff"])
        self.assertEqual(len(self.wrote_note(result)), 1)
        self.assertEqual(self.log_texts()[-1], "handoff written by lead-a", "a plain run marks nothing")

    def test_save_from_the_writing_session_still_says_it_once(self):
        self.write_handoff_as("lead-a")
        self.assertEqual(len(self.wrote_note(self.save_as("lead-a"))), 1)

    def test_control_another_sessions_plain_run_has_no_such_note(self):
        self.write_handoff_as("lead-a")
        result = self.plain_as("lead-b")
        self.assertIsNotNone(result["handoff"])
        self.assertEqual(self.wrote_note(result), [])
        self.assertEqual(self.log_texts()[-1], "handoff written by lead-a")

    def test_control_no_note_once_the_handoff_is_read(self):
        self.write_handoff_as("lead-a")
        self.save_as("lead-b")
        self.assertEqual(self.wrote_note(self.plain_as("lead-a")), [])


HEAD = "abc1234def5678"


class GatesTest(CliTestCase):
    """Spec 006, E5."""

    def setUp(self):
        CliTestCase.setUp(self)
        self.calls = []
        self.items = 1
        self.pr = None

    def gh(self, args):
        self.calls.append(args[:2] + ([args[2]] if args[:2] == ["project", "item-list"] else
                                      [args[args.index("-R") + 1]] if "-R" in args else []))
        if args[:2] == ["project", "item-list"]:
            items = [{"id": f"PVTI_{n}", "title": f"I{n}", "status": self.stage, "labels": [],
                      "content": {"type": "Issue", "number": n, "title": f"I{n}", "repository": "o/r", "url": "u"}}
                     for n in range(1, self.items + 1)]
            return {"items": items, "totalCount": len(items)}
        if args[:2] == ["pr", "list"]:
            return [self.pr] if self.pr else []
        if args[:2] == ["issue", "list"]:
            return [{"number": n, "state": "OPEN"} for n in range(1, self.items + 1)]
        raise AssertionError(f"unexpected gh call {args}")

    def brief(self, *argv):
        code, out, err = self.run_cli(*argv)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def green_pr(self):
        return {"number": 7, "title": "PR", "url": "u", "state": "OPEN", "isDraft": False, "headRefName": "b",
                "headRefOid": HEAD, "closingIssuesReferences": [{"number": 1}],
                "statusCheckRollup": [{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"}]}

    def test_gates_come_after_attention(self):
        keys = list(self.brief())
        self.assertIn("gates", keys)
        self.assertEqual(keys.index("gates"), keys.index("attention") + 1)

    def test_spec_waiting_for_approval_is_a_gate_until_answered(self):
        self.assertEqual([(g["item"], g["kind"]) for g in self.brief()["gates"]], [("o/r#1", "spec-approval")])
        state.update_item("o--r--1", approval={"said": "ok", "at": "T", "where": "lead",
                                               "impact": "low", "miss": "low"})
        self.assertEqual(self.brief()["gates"], [])

    def test_prs_carry_their_head(self):
        self.pr = self.green_pr()
        self.assertEqual(self.brief()["facts"]["items"][0]["pr"]["head"], HEAD)

    def test_merge_gate_replaces_the_attention_line(self):
        self.stage, self.pr = "Review", self.green_pr()
        result = self.brief()
        self.assertEqual(result["gates"], [])
        self.assertEqual(result["attention"], ["o/r#1: PR #7 is green but has no clean review of abc1234"])
        state.update_item("o--r--1", review={"commit": "abc1234", "must_fix": 0, "nits": 0})
        result = self.brief()
        self.assertEqual([g["kind"] for g in result["gates"]], ["merge"])
        self.assertFalse(any("merge on your word" in line for line in result["attention"]))
        self.assertEqual(result["attention"], [])

    def expected_calls(self):
        return [["project", "item-list", "1"], ["pr", "list", "o/r"], ["issue", "list", "o/r"]]

    def test_budget_one_item(self):
        # Guard: today's calls for a one-item board; they must not change.
        self.brief()
        self.assertEqual(self.calls, self.expected_calls())

    def test_budget_thirty_items_all_with_gates(self):
        self.items = 30
        for n in range(1, 31):
            state.update_item(f"o--r--{n}", questions=["q"], rejects=2, machine=[{"text": "m", "at": "T"}])
        result = self.brief()
        self.assertEqual(len(result["gates"]), 30 * 4)  # spec-approval, question, refusal, machine
        self.assertEqual(self.calls, self.expected_calls())


MACHINE_HANDOFF = GOOD_HANDOFF  # since spec 006, its only open gate is a machine gate


class HandoffGatesTest(CliTestCase):
    """Spec 006, E6: brief cross-checks the handoff's machine gates with the item files."""

    def setUp(self):
        CliTestCase.setUp(self)
        (self.home / "handoff.md").write_text(MACHINE_HANDOFF)
        (self.home / "log.md").write_text("# lead log\n\n- 2026-12-05T09:00:00+00:00 handoff written by lead-a\n")

    def machine_notes(self):
        code, out, err = self.run_cli()
        self.assertEqual(code, 0, err)
        return [n for n in json.loads(out)["notes"] if "machine gate" in n]

    def test_unrecorded_machine_gate_is_noted(self):
        notes = self.machine_notes()
        self.assertEqual(len(notes), 1)
        self.assertIn("o/r#1", notes[0])

    def test_control_recorded_machine_gate_is_not_noted(self):
        state.update_item("o--r--1", machine=[{"text": "install on the laptop", "at": "T"}])
        self.assertEqual(self.machine_notes(), [])


if __name__ == "__main__":
    unittest.main()
