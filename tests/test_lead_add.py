"""Tests for lead/add.py. Run: python3 -m unittest tests/test_lead_add.py

Spec 003, evals E1 to E4: add.py puts an existing, open issue on the board in
Idea, is a no-op when the issue is already there, refuses repos that aren't in
config, and writes nothing when it refuses or fails.

E8 (CaseTest): repo names compare to config case-insensitively.

Spec 005, E7 (NewIssueTest): `add.py --new` files a report's follow-up as an
issue and puts it in Idea, unless an open issue with the same title exists.
Spec 005, E16 (FiledButNotAddedTest): when the issue is filed but the board add
fails, the error names the filed issue, so nobody files it again.
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lead"))
import facts  # noqa: E402
import state  # noqa: E402

try:
    import add  # noqa: E402
except ImportError:  # not built yet: every test fails with a clear message
    add = None

STAGES = ["Idea", "Spec", "Build", "Review", "Done"]
STAGE_OPTIONS = [{"id": f"opt-{name}", "name": name} for name in STAGES]
CONFIG = {"owner": "me", "project": "1", "repos": {"o/r": "~/code/r"}}


def board_item(number, stage, repo="o/r", item_id=None):
    return {"id": item_id or f"PVTI_{number}", "title": f"Item {number}", "status": stage, "labels": [],
            "content": {"type": "Issue", "number": number, "title": f"Item {number}", "repository": repo,
                        "url": f"https://github.com/{repo}/issues/{number}"}}


class FakeGh:
    """Stand-in for `gh`: one repo's issues and one board."""

    def __init__(self, board=(), issues=None, options=STAGE_OPTIONS, total=None):
        self.board = list(board)
        self.issues = issues if issues is not None else {
            ("o/r", 12): {"number": 12, "title": "Twelve", "state": "OPEN",
                          "url": "https://github.com/o/r/issues/12"},
        }
        self.options = options
        self.total = total
        self.item_adds = []
        self.edits = []

    def writes(self):
        return self.item_adds + self.edits

    def __call__(self, args):
        if args[:2] == ["issue", "view"]:
            key = (args[args.index("-R") + 1], int(args[2]))
            if key not in self.issues:
                raise facts.FactsError(f"gh issue view failed: Could not resolve to an issue {key[1]}")
            return self.issues[key]
        if args[:2] == ["project", "item-list"]:
            total = self.total if self.total is not None else len(self.board)
            return {"items": self.board, "totalCount": total}
        if args[:2] == ["project", "view"]:
            return {"id": "PVT_project"}
        if args[:2] == ["project", "field-list"]:
            return {"fields": [{"id": "FIELD_status", "name": "Status", "type": "ProjectV2SingleSelectField",
                                "options": self.options}]}
        if args[:2] == ["project", "item-add"]:
            self.item_adds.append(args)
            return {"id": "PVTI_new", "title": "Twelve", "type": "Issue"}
        if args[:2] == ["project", "item-edit"]:
            self.edits.append(args)
            return {}
        raise AssertionError(f"unexpected gh call {args}")


def arg(args, flag):
    return args[args.index(flag) + 1] if flag in args else None


class AddTestCase(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(add, "lead/add.py doesn't exist yet")
        self.home = Path(tempfile.mkdtemp(prefix="harness-home-"))
        patcher = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.write_config(CONFIG)

    def write_config(self, config):
        (self.home / "config.json").write_text(json.dumps(config))

    def run_cli(self, ref, gh):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = add.main([ref], gh=gh)
        self.output = out.getvalue()
        return code

    def result(self):
        return json.loads(self.output)

    def item_file(self, number=12):
        return state.path_for(state.item_id("o/r", number))


class AddTest(AddTestCase):
    """E1: an open issue from a configured repo lands on the board in Idea."""

    def test_adds_the_issue_and_sets_idea(self):
        gh = FakeGh()
        self.assertEqual(self.run_cli("o/r#12", gh), 0)
        self.assertEqual(self.result()["outcome"], "added")
        self.assertEqual(len(gh.item_adds), 1)
        added = gh.item_adds[0]
        self.assertEqual(arg(added, "--url"), "https://github.com/o/r/issues/12")
        self.assertEqual(arg(added, "--owner"), "me", "owner comes from config")
        self.assertIn("1", added[2:3], "board number comes from config")
        self.assertEqual(len(gh.edits), 1)
        edit = gh.edits[0]
        self.assertEqual(arg(edit, "--id"), "PVTI_new", "the stage is set on the item item-add returned")
        self.assertEqual(arg(edit, "--project-id"), "PVT_project")
        self.assertEqual(arg(edit, "--field-id"), "FIELD_status")
        self.assertEqual(arg(edit, "--single-select-option-id"), "opt-Idea")

    def test_board_calls_ask_gh_for_json(self):
        # Every gh call is parsed as JSON (see move.py's same test).
        gh = FakeGh()
        self.run_cli("o/r#12", gh)
        for call in gh.writes():
            self.assertEqual(arg(call, "--format"), "json", call)

    def test_the_add_is_recorded_in_the_item_file(self):
        self.run_cli("o/r#12", FakeGh())
        item = state.read_item(state.item_id("o/r", 12))
        self.assertEqual(item["fields"]["repo"], "o/r")
        self.assertEqual(item["fields"]["number"], 12)
        self.assertEqual(item["fields"]["title"], "Twelve")
        self.assertEqual(item["fields"]["stage"], "Idea")
        self.assertEqual(len(item["log"]), 1)
        self.assertIn("added", item["log"][0]["text"])

    def test_adds_to_an_empty_board(self):
        # Unlike facts.py, an empty board is fine here: it's how the first item gets on.
        gh = FakeGh(board=[])
        self.assertEqual(self.run_cli("o/r#12", gh), 0)
        self.assertEqual(len(gh.item_adds), 1)

    def test_other_items_on_the_board_are_left_alone(self):
        gh = FakeGh(board=[board_item(3, "Build")])
        self.assertEqual(self.run_cli("o/r#12", gh), 0)
        self.assertEqual(self.result()["outcome"], "added")
        self.assertEqual([arg(e, "--id") for e in gh.edits], ["PVTI_new"])


class NoOpTest(AddTestCase):
    """E2: already on the board means no change, in any stage."""

    def test_already_on_the_board_in_any_stage_is_unchanged(self):
        for stage in STAGES:
            with self.subTest(stage=stage):
                gh = FakeGh(board=[board_item(12, stage)])
                self.assertEqual(self.run_cli("o/r#12", gh), 0)
                result = self.result()
                self.assertEqual(result["outcome"], "unchanged")
                self.assertEqual(result["stage"], stage)
                self.assertEqual(gh.writes(), [], "add never moves an item, least of all backwards")

    def test_same_number_in_another_repo_is_not_a_match(self):
        self.write_config({**CONFIG, "repos": {"o/r": "~/code/r", "o/other": "~/code/other"}})
        gh = FakeGh(board=[board_item(12, "Build", repo="o/other")])
        self.assertEqual(self.run_cli("o/r#12", gh), 0)
        self.assertEqual(self.result()["outcome"], "added")
        self.assertEqual(len(gh.item_adds), 1)

    def test_on_the_board_with_no_stage_gets_idea_without_a_second_add(self):
        # An earlier add stopped between item-add and item-edit: re-running repairs it.
        gh = FakeGh(board=[board_item(12, None, item_id="PVTI_half")])
        self.assertEqual(self.run_cli("o/r#12", gh), 0)
        self.assertEqual(gh.item_adds, [])
        self.assertEqual(len(gh.edits), 1)
        self.assertEqual(arg(gh.edits[0], "--id"), "PVTI_half")
        self.assertEqual(arg(gh.edits[0], "--single-select-option-id"), "opt-Idea")
        self.assertEqual(state.read_item(state.item_id("o/r", 12))["fields"]["stage"], "Idea")


class RefuseTest(AddTestCase):
    """E3: only open issues from configured repos; a refusal writes nothing."""

    def assert_refused(self, ref, gh, mentions):
        self.assertEqual(self.run_cli(ref, gh), 1)
        result = self.result()
        self.assertEqual(result["outcome"], "refused")
        self.assertTrue(any(mentions in r for r in result["reasons"]), result["reasons"])
        self.assertEqual(gh.writes(), [], "a refusal must never touch the board")

    def test_repo_not_in_config_is_refused(self):
        gh = FakeGh(issues={("x/y", 12): {"number": 12, "title": "Not ours", "state": "OPEN",
                                          "url": "https://github.com/x/y/issues/12"}})
        self.assert_refused("x/y#12", gh, "config")
        self.assertFalse(state.path_for(state.item_id("x/y", 12)).exists(), "no item file for a refused add")

    def test_closed_issue_is_refused(self):
        gh = FakeGh(issues={("o/r", 12): {"number": 12, "title": "Twelve", "state": "CLOSED",
                                          "url": "https://github.com/o/r/issues/12"}})
        self.assert_refused("o/r#12", gh, "closed")
        self.assertFalse(self.item_file().exists(), "no item file for a refused add")

    def test_pull_request_is_refused(self):
        # `gh issue view` answers for PRs too; only issues go on the board.
        gh = FakeGh(issues={("o/r", 12): {"number": 12, "title": "A PR", "state": "OPEN",
                                          "url": "https://github.com/o/r/pull/12"}})
        self.assert_refused("o/r#12", gh, "pull request")
        self.assertFalse(self.item_file().exists(), "no item file for a refused add")

    def test_issue_that_lives_in_another_repo_is_refused(self):
        # A transferred issue answers under its old name; its URL names the repo it is in now.
        gh = FakeGh(issues={("o/r", 12): {"number": 12, "title": "Moved", "state": "OPEN",
                                          "url": "https://github.com/x/y/issues/12"}})
        self.assert_refused("o/r#12", gh, "x/y")
        self.assertFalse(self.item_file().exists(), "no item file for a refused add")
        self.assertFalse(state.path_for(state.item_id("x/y", 12)).exists())

    def test_control_the_same_issue_open_in_a_configured_repo_is_added(self):
        gh = FakeGh()
        self.assertEqual(self.run_cli("o/r#12", gh), 0)
        self.assertEqual(len(gh.item_adds), 1)


class ErrorTest(AddTestCase):
    """E4: errors exit 2 and leave the board and item files untouched."""

    def assert_error(self, ref, gh):
        self.assertEqual(self.run_cli(ref, gh), 2)
        self.assertEqual(gh.writes(), [])
        self.assertFalse(self.item_file().exists())

    def test_no_config(self):
        (self.home / "config.json").unlink()
        self.assert_error("o/r#12", FakeGh())

    def test_config_without_owner_or_project(self):
        for broken in ({"project": "1", "repos": CONFIG["repos"]}, {"owner": "me", "repos": CONFIG["repos"]}):
            with self.subTest(config=broken):
                self.write_config(broken)
                self.assert_error("o/r#12", FakeGh())

    def test_config_that_is_not_json(self):
        (self.home / "config.json").write_text("{owner: me")
        self.assert_error("o/r#12", FakeGh())

    def test_bad_item_reference(self):
        for ref in ("o/r12", "#12", "o/r#twelve", "r#12"):
            with self.subTest(ref=ref):
                self.assert_error(ref, FakeGh())

    def test_issue_that_does_not_exist(self):
        self.assert_error("o/r#12", FakeGh(issues={}))

    def test_partly_read_board(self):
        self.assert_error("o/r#12", FakeGh(board=[board_item(3, "Build")], total=600))

    def test_board_without_an_idea_option(self):
        gh = FakeGh(options=[o for o in STAGE_OPTIONS if o["name"] != "Idea"])
        self.assert_error("o/r#12", gh)


class CaseTest(AddTestCase):
    """E8: repo names compare to config case-insensitively (Tim, 2026-12-04)."""

    def issue(self, key_repo, url_repo="o/r"):
        return {(key_repo, 12): {"number": 12, "title": "Twelve", "state": "OPEN",
                                 "url": f"https://github.com/{url_repo}/issues/12"}}

    def test_config_in_another_case_still_matches(self):
        self.write_config({**CONFIG, "repos": {"O/R": "~/code/r"}})
        gh = FakeGh()
        self.assertEqual(self.run_cli("o/r#12", gh), 0)
        self.assertEqual(self.result()["outcome"], "added")
        self.assertEqual(len(gh.item_adds), 1)

    def test_recorded_under_githubs_spelling(self):
        # The ref is typed in another case; the item file uses the name from the issue's URL.
        gh = FakeGh(issues=self.issue("O/R"))
        self.assertEqual(self.run_cli("O/R#12", gh), 0)
        self.assertEqual(state.read_item(state.item_id("o/r", 12))["fields"]["repo"], "o/r")
        self.assertFalse(state.path_for(state.item_id("O/R", 12)).exists())

    def test_on_the_board_under_another_case_is_unchanged(self):
        gh = FakeGh(board=[board_item(12, "Build")], issues=self.issue("O/R"))
        self.assertEqual(self.run_cli("O/R#12", gh), 0)
        self.assertEqual(self.result()["outcome"], "unchanged")
        self.assertEqual(gh.writes(), [])

    def test_control_an_unconfigured_repo_is_still_refused(self):
        gh = FakeGh(issues=self.issue("X/Y", url_repo="x/y"))
        self.assertEqual(self.run_cli("X/Y#12", gh), 1)
        self.assertEqual(gh.writes(), [])


class CliTest(AddTestCase):
    def test_exit_codes(self):
        self.assertEqual(self.run_cli("o/r#12", FakeGh()), 0)
        self.assertEqual(self.run_cli("o/r#12", FakeGh(board=[board_item(12, "Spec")])), 0)
        self.assertEqual(self.run_cli("x/y#12", FakeGh()), 1)
        self.assertEqual(self.run_cli("not-an-item", FakeGh()), 2)

    def test_prints_the_outcome_as_json(self):
        self.run_cli("o/r#12", FakeGh())
        result = self.result()
        self.assertEqual(result["outcome"], "added")
        self.assertEqual(result["stage"], "Idea")
        self.assertEqual(result["reasons"], [])


class FilingGh(FakeGh):
    """FakeGh that can also list and create issues."""

    def __init__(self, open_titles=(), **kw):
        super().__init__(**kw)
        self.open = [{"number": 20 + i, "title": title, "url": f"https://github.com/o/r/issues/{20 + i}"}
                     for i, title in enumerate(open_titles)]
        for issue in self.open:
            self.issues[("o/r", issue["number"])] = {**issue, "state": "OPEN"}
        self.created = []

    def writes(self):
        return self.created + super().writes()

    def __call__(self, args):
        if args[:2] == ["issue", "list"]:
            return self.open
        if args[:2] == ["issue", "create"]:
            self.created.append(args)
            url = "https://github.com/o/r/issues/30"
            self.issues[("o/r", 30)] = {"number": 30, "title": arg(args, "--title"), "state": "OPEN", "url": url}
            return url
        return super().__call__(args)


class NewIssueTest(AddTestCase):
    """E7: --new files a follow-up once, then adds it to Idea."""

    def file(self, gh, *extra, repo="o/r", title="Brief shows stale CI", why="Seen while building o/r#12."):
        out = io.StringIO()
        argv = ["--new", repo, "--title", title, "--why", why, *extra]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = add.main(argv, gh=gh)
        self.output = out.getvalue()
        return code

    def test_files_a_new_issue_and_adds_it_to_idea(self):
        gh = FilingGh()
        self.assertEqual(self.file(gh), 0)
        self.assertEqual(len(gh.created), 1)
        self.assertEqual(arg(gh.created[0], "-R"), "o/r")
        self.assertEqual(arg(gh.created[0], "--title"), "Brief shows stale CI")
        self.assertIn("Seen while building o/r#12.", arg(gh.created[0], "--body"))
        result = self.result()
        self.assertEqual((result["outcome"], result["issue"], result["created"]), ("added", "o/r#30", True))
        self.assertEqual(len(gh.item_adds), 1)
        self.assertEqual(arg(gh.item_adds[0], "--url"), "https://github.com/o/r/issues/30")

    def test_an_open_issue_with_the_same_title_is_not_filed_again(self):
        gh = FilingGh(open_titles=["  brief SHOWS stale   ci "])
        self.assertEqual(self.file(gh), 0)
        self.assertEqual(gh.created, [])
        result = self.result()
        self.assertEqual((result["issue"], result["created"]), ("o/r#20", False))
        self.assertEqual(arg(gh.item_adds[0], "--url"), "https://github.com/o/r/issues/20")

    def test_control_a_different_title_is_filed(self):
        gh = FilingGh(open_titles=["Brief shows stale CI checks"])
        self.assertEqual(self.file(gh), 0)
        self.assertEqual(len(gh.created), 1)

    def test_a_repo_missing_from_config_is_refused_before_anything_is_filed(self):
        gh = FilingGh()
        self.assertEqual(self.file(gh, repo="x/y"), 1)
        self.assertEqual(gh.writes(), [])
        self.assertEqual(self.result()["outcome"], "refused")

    def test_a_blank_title_or_why_is_an_error_and_files_nothing(self):
        for kw in ({"title": "  "}, {"why": ""}):
            with self.subTest(**kw):
                gh = FilingGh()
                self.assertEqual(self.file(gh, **kw), 2)
                self.assertEqual(gh.writes(), [])

    def test_control_the_old_form_still_adds_an_existing_issue(self):
        self.assertEqual(self.run_cli("o/r#12", FakeGh()), 0)
        self.assertEqual(self.result()["outcome"], "added")


class FiledButNotAddedTest(AddTestCase):
    """E16: the issue was filed, then the board add failed: the error names the issue."""

    def run_new(self, gh):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = add.main(["--new", "o/r", "--title", "Brief shows stale CI", "--why", "w"], gh=gh)
        return code, err.getvalue()

    def test_a_failed_board_add_names_the_filed_issue(self):
        gh = FilingGh(total=600)  # a partly read board makes the add fail
        code, err = self.run_new(gh)
        self.assertEqual(code, 2)
        self.assertEqual(len(gh.created), 1)
        self.assertIn("o/r#30", err)
        self.assertIn("add.py o/r#30", err)

    def test_control_a_failure_before_filing_names_no_issue(self):
        gh = FilingGh()
        gh.open = None  # the open issues can't be read
        code, err = self.run_new(gh)
        self.assertEqual(code, 2)
        self.assertEqual(gh.created, [])
        self.assertNotIn("#30", err)


if __name__ == "__main__":
    unittest.main()
