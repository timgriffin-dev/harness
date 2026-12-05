"""Tests for lead/report.py. Run: python3 -m unittest tests/test_lead_report.py

Spec 001, eval E4: the report checker accepts a true report and rejects one whose
PR doesn't exist or whose CI is red.

Spec 003, eval E5 (SpecStepTest): a done spec is one whose evals all fail first;
a done build still means no failing evals.

Spec 005, eval E5 (FollowupsTest): a report may list follow-ups for lead to file.
Spec 005, eval E6 (ReviewFindingsTest): a done review counts its findings and
names the commit it reviewed, which must be the PR's head.
Spec 005, eval E15 (DefaultBranchTest): a spec or build on the repo's default
branch is rejected.
Spec 006, eval E3 (RecordTest): `check --record` writes the verdict, questions,
review and Tim's in-session answers to the item file; a plain check writes
nothing; a report can't answer a merge or a refusal.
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
import report  # noqa: E402
import facts  # noqa: E402
import state  # noqa: E402

GOOD = {
    "item": "o/r#12",
    "step": "build",
    "result": "done",
    "branch": "feature",
    "pr": 7,
    "evals": {"passed": 5, "failed": 0},
    "summary": "Built phases 1 and 2.",
    "questions": [],
}


def message(report_dict, before="All done, here's my report.", after=""):
    return f"{before}\n\n```lead-report\n{json.dumps(report_dict, indent=2)}\n```\n{after}"


def green():
    return [{"__typename": "CheckRun", "name": "evals", "status": "COMPLETED", "conclusion": "SUCCESS"}]


def red():
    return [{"__typename": "CheckRun", "name": "evals", "status": "COMPLETED", "conclusion": "FAILURE"}]


def running():
    return [{"__typename": "CheckRun", "name": "evals", "status": "IN_PROGRESS", "conclusion": None}]


def fake_gh(prs=None, branches=("feature",), default="main"):
    """A stand-in for `gh`: prs maps (repo, number) to a PR's JSON."""
    prs = prs if prs is not None else {("o/r", 7): pr_json()}

    def gh(args):
        if args[0] == "api" and "/branches/" not in args[1]:
            if default is None:
                raise facts.FactsError("gh api failed: Not Found (HTTP 404)")
            return {"full_name": args[1].split("/", 1)[1], "default_branch": default}
        if args[:2] == ["pr", "view"]:
            key = (args[args.index("-R") + 1], int(args[2]))
            if key not in prs:
                raise facts.FactsError(f"gh pr view failed: no pull request {key[1]}")
            return prs[key]
        if args[0] == "api" and "/branches/" in args[1]:
            name = args[1].rsplit("/branches/", 1)[1]
            if name not in branches:
                raise facts.FactsError("gh api failed: Branch not found (HTTP 404)")
            return {"name": name}
        raise AssertionError(f"unexpected gh call {args}")

    return gh


def pr_json(number=7, state="OPEN", branch="feature", closes=(12,), checks=None, head="abc1234def5678"):
    return {
        "number": number,
        "headRefOid": head,
        "url": f"https://github.com/o/r/pull/{number}",
        "state": state,
        "headRefName": branch,
        "closingIssuesReferences": [{"number": n} for n in closes],
        "statusCheckRollup": green() if checks is None else checks,
    }


def with_changes(**changes):
    c = copy.deepcopy(GOOD)
    c.update(changes)
    return c


class ParseTest(unittest.TestCase):
    def test_reads_the_report_out_of_a_message(self):
        self.assertEqual(report.parse_report(message(GOOD)), GOOD)

    def test_no_report_is_an_error(self):
        with self.assertRaises(report.ReportError):
            report.parse_report("I finished everything, trust me.")

    def test_two_reports_is_an_error(self):
        with self.assertRaises(report.ReportError):
            report.parse_report(message(GOOD) + message(GOOD))

    def test_bad_json_is_an_error(self):
        with self.assertRaises(report.ReportError):
            report.parse_report("```lead-report\n{not json}\n```")

    def test_missing_field_is_an_error(self):
        broken = copy.deepcopy(GOOD)
        del broken["result"]
        with self.assertRaises(report.ReportError):
            report.parse_report(message(broken))

    def test_unknown_field_is_an_error(self):
        with self.assertRaises(report.ReportError):
            report.parse_report(message(with_changes(approved_by="tim")))

    def test_bad_values_are_errors(self):
        for bad in (
            {"step": "deploy"},
            {"result": "probably done"},
            {"item": "o/r12"},
            {"pr": "seven"},
            {"evals": {"passed": 5}},
            {"evals": {"passed": -1, "failed": 0}},
            {"questions": "none"},
        ):
            with self.subTest(bad=bad), self.assertRaises(report.ReportError):
                report.parse_report(message(with_changes(**bad)))


class CheckTest(unittest.TestCase):
    """E4: accept a true report; reject false claims."""

    def check(self, c, gh=None):
        return report.check_report(c, gh=gh or fake_gh())

    def test_true_report_is_accepted(self):
        verdict = self.check(GOOD)
        self.assertEqual(verdict["verdict"], "accept", verdict["reasons"])
        self.assertEqual(verdict["reasons"], [])

    def test_pr_that_does_not_exist_is_rejected(self):
        verdict = self.check(with_changes(pr=99))
        self.assertEqual(verdict["verdict"], "reject")
        self.assertTrue(any("99" in r for r in verdict["reasons"]))

    def test_red_ci_is_rejected(self):
        verdict = self.check(GOOD, gh=fake_gh(prs={("o/r", 7): pr_json(checks=red())}))
        self.assertEqual(verdict["verdict"], "reject")
        self.assertTrue(any("CI" in r for r in verdict["reasons"]))

    def test_no_ci_at_all_is_rejected(self):
        # Fail closed: "no checks ran" is not "evals pass".
        verdict = self.check(GOOD, gh=fake_gh(prs={("o/r", 7): pr_json(checks=[])}))
        self.assertEqual(verdict["verdict"], "reject")

    def test_running_ci_means_wait(self):
        verdict = self.check(GOOD, gh=fake_gh(prs={("o/r", 7): pr_json(checks=running())}))
        self.assertEqual(verdict["verdict"], "wait")

    def test_done_build_without_a_pr_is_rejected(self):
        self.assertEqual(self.check(with_changes(pr=None))["verdict"], "reject")

    def test_pr_on_another_branch_is_rejected(self):
        verdict = self.check(GOOD, gh=fake_gh(prs={("o/r", 7): pr_json(branch="other")}))
        self.assertEqual(verdict["verdict"], "reject")

    def test_pr_that_does_not_close_the_item_is_rejected(self):
        verdict = self.check(GOOD, gh=fake_gh(prs={("o/r", 7): pr_json(closes=(3,))}))
        self.assertEqual(verdict["verdict"], "reject")

    def test_closed_unmerged_pr_is_rejected(self):
        verdict = self.check(GOOD, gh=fake_gh(prs={("o/r", 7): pr_json(state="CLOSED")}))
        self.assertEqual(verdict["verdict"], "reject")

    def test_done_with_failing_evals_contradicts_itself(self):
        verdict = self.check(with_changes(evals={"passed": 4, "failed": 1}))
        self.assertEqual(verdict["verdict"], "reject")

    def test_spec_step_needs_its_branch_to_exist(self):
        # A done spec shows its evals failing first (spec 003, #18).
        spec_report = with_changes(step="spec", pr=None, branch="spec-branch", evals={"passed": 0, "failed": 5})
        self.assertEqual(self.check(spec_report, gh=fake_gh(branches=("spec-branch",)))["verdict"], "accept")
        self.assertEqual(self.check(spec_report, gh=fake_gh(branches=()))["verdict"], "reject")

    def test_blocked_report_is_accepted_without_a_pr(self):
        blocked = with_changes(result="blocked", pr=None, questions=["Which board?"])
        self.assertEqual(self.check(blocked)["verdict"], "accept")

    def test_blocked_report_naming_a_missing_pr_is_rejected(self):
        blocked = with_changes(result="blocked", pr=99)
        self.assertEqual(self.check(blocked)["verdict"], "reject")

    def test_every_reason_is_listed_not_just_the_first(self):
        bad = with_changes(evals={"passed": 0, "failed": 2})
        verdict = self.check(bad, gh=fake_gh(prs={("o/r", 7): pr_json(checks=red(), branch="other")}))
        self.assertGreaterEqual(len(verdict["reasons"]), 3)


class SpecStepTest(unittest.TestCase):
    """Spec 003, E5: a done spec shows every eval failing first, on a pushed branch."""

    def spec(self, passed, failed, branch="spec-branch"):
        return with_changes(step="spec", pr=None, branch=branch, evals={"passed": passed, "failed": failed})

    def check(self, rep, branches=("spec-branch",)):
        return report.check_report(rep, gh=fake_gh(branches=branches))

    def test_every_eval_failing_on_a_pushed_branch_is_accepted(self):
        # The report for timgriffin-dev/harness#2 that was rejected: 6 evals, all failing first.
        verdict = self.check(self.spec(passed=0, failed=6))
        self.assertEqual(verdict["verdict"], "accept", verdict["reasons"])
        self.assertEqual(verdict["reasons"], [])

    def test_a_passing_eval_is_rejected_and_says_why(self):
        for passed, failed in ((1, 5), (5, 0)):
            with self.subTest(passed=passed, failed=failed):
                verdict = self.check(self.spec(passed, failed))
                self.assertEqual(verdict["verdict"], "reject")
                self.assertTrue(any("pass" in r for r in verdict["reasons"]), verdict["reasons"])

    def test_no_evals_at_all_is_rejected(self):
        verdict = self.check(self.spec(passed=0, failed=0))
        self.assertEqual(verdict["verdict"], "reject")
        self.assertTrue(any("eval" in r for r in verdict["reasons"]), verdict["reasons"])

    def test_failing_first_on_an_unpushed_branch_is_still_rejected(self):
        verdict = self.check(self.spec(passed=0, failed=6), branches=())
        self.assertEqual(verdict["verdict"], "reject")
        self.assertTrue(any("spec-branch" in r for r in verdict["reasons"]), verdict["reasons"])

    def test_failing_first_without_a_branch_is_still_rejected(self):
        self.assertEqual(self.check(self.spec(passed=0, failed=6, branch=None))["verdict"], "reject")

    def test_control_the_same_counts_on_a_done_build_are_rejected(self):
        # The build rule stays: done means no failing evals.
        verdict = report.check_report(with_changes(evals={"passed": 0, "failed": 6}), gh=fake_gh())
        self.assertEqual(verdict["verdict"], "reject")
        self.assertTrue(any("failing" in r for r in verdict["reasons"]), verdict["reasons"])

    def test_blocked_spec_with_passing_evals_is_not_judged_on_counts(self):
        blocked = with_changes(step="spec", result="blocked", pr=None, branch=None,
                               evals={"passed": 3, "failed": 0}, questions=["Which board?"])
        self.assertEqual(report.check_report(blocked, gh=fake_gh())["verdict"], "accept")


FOLLOWUP = {"repo": "o/r", "title": "Brief shows stale CI", "why": "Seen while building #12."}


class FollowupsTest(unittest.TestCase):
    """E5: followups is an optional list of {repo, title, why}; lead files them."""

    def test_a_report_with_followups_is_read_and_accepted(self):
        rep = report.parse_report(message(with_changes(followups=[FOLLOWUP])))
        self.assertEqual(rep["followups"], [FOLLOWUP])
        verdict = report.check_report(rep, gh=fake_gh())
        self.assertEqual(verdict["verdict"], "accept", verdict["reasons"])
        self.assertEqual(verdict["report"]["followups"], [FOLLOWUP])

    def test_an_empty_list_is_fine(self):
        self.assertEqual(report.parse_report(message(with_changes(followups=[])))["followups"], [])

    def test_control_a_report_without_followups_still_reads(self):
        self.assertEqual(report.parse_report(message(GOOD)), GOOD)

    def test_bad_followups_are_errors(self):
        for bad in (
            "file an issue",
            ["Brief shows stale CI"],
            [{"repo": "o/r", "title": "T"}],
            [{"repo": "o/r", "title": "", "why": "w"}],
            [{"repo": "or", "title": "T", "why": "w"}],
            [{"repo": "o/r", "title": "T", "why": "w", "labels": ["bug"]}],
            [{"repo": "o/r", "title": 5, "why": "w"}],
        ):
            with self.subTest(bad=bad), self.assertRaises(report.ReportError):
                report.parse_report(message(with_changes(followups=bad)))


REVIEW = with_changes(step="review", evals={"passed": 5, "failed": 0},
                      findings={"must_fix": 0, "nits": 2, "commit": "abc1234"})


class ReviewFindingsTest(unittest.TestCase):
    """E6: a done review counts must-fix and nit findings, on the PR's head commit."""

    def check(self, rep, gh=None):
        return report.check_report(report.parse_report(message(rep)), gh=gh or fake_gh())

    def test_a_clean_review_of_the_head_commit_is_accepted(self):
        verdict = self.check(REVIEW)
        self.assertEqual(verdict["verdict"], "accept", verdict["reasons"])

    def test_a_review_with_must_fix_findings_is_still_accepted(self):
        # The review step is done; lead sends the findings back as a build step.
        rep = copy.deepcopy(REVIEW)
        rep["findings"]["must_fix"] = 2
        verdict = self.check(rep)
        self.assertEqual(verdict["verdict"], "accept", verdict["reasons"])
        self.assertEqual(verdict["report"]["findings"]["must_fix"], 2)

    def test_a_done_review_without_findings_is_rejected(self):
        rep = copy.deepcopy(REVIEW)
        del rep["findings"]
        verdict = self.check(rep)
        self.assertEqual(verdict["verdict"], "reject")
        self.assertTrue(any("findings" in r for r in verdict["reasons"]), verdict["reasons"])

    def test_a_review_of_an_older_commit_is_rejected(self):
        rep = copy.deepcopy(REVIEW)
        rep["findings"]["commit"] = "0ld0ld0"
        verdict = self.check(rep)
        self.assertEqual(verdict["verdict"], "reject")
        self.assertTrue(any("commit" in r for r in verdict["reasons"]), verdict["reasons"])

    def test_a_full_head_sha_matches_too(self):
        rep = copy.deepcopy(REVIEW)
        rep["findings"]["commit"] = "abc1234def5678"
        self.assertEqual(self.check(rep)["verdict"], "accept")

    def test_a_too_short_commit_is_rejected(self):
        rep = copy.deepcopy(REVIEW)
        rep["findings"]["commit"] = "abc"
        verdict = self.check(rep)
        self.assertEqual(verdict["verdict"], "reject")

    def test_bad_findings_are_errors(self):
        for bad in (
            {"must_fix": 0, "nits": 0},
            {"must_fix": -1, "nits": 0, "commit": "abc1234"},
            {"must_fix": 0, "nits": 0, "commit": "abc1234", "blockers": 1},
            {"must_fix": True, "nits": 0, "commit": "abc1234"},
            "none",
        ):
            with self.subTest(bad=bad), self.assertRaises(report.ReportError):
                report.parse_report(message(with_changes(step="review", findings=bad)))

    def test_findings_on_another_step_are_an_error(self):
        with self.assertRaises(report.ReportError):
            report.parse_report(message(with_changes(findings={"must_fix": 0, "nits": 0, "commit": "abc1234"})))

    def test_control_a_build_without_findings_is_still_accepted(self):
        self.assertEqual(self.check(GOOD)["verdict"], "accept")


class DefaultBranchTest(unittest.TestCase):
    """E15: a spec or build never lands on the repo's default branch (review of PR #25)."""

    def spec_on(self, branch, result="done"):
        return with_changes(step="spec", result=result, branch=branch, pr=None, evals={"passed": 0, "failed": 3})

    def test_a_done_spec_on_main_is_rejected(self):
        verdict = report.check_report(self.spec_on("main"), gh=fake_gh(branches=("feature", "main")))
        self.assertEqual(verdict["verdict"], "reject")
        self.assertTrue(any("default branch" in r for r in verdict["reasons"]), verdict["reasons"])

    def test_a_blocked_spec_on_main_is_rejected_too(self):
        verdict = report.check_report(self.spec_on("main", result="blocked"), gh=fake_gh(branches=("main",)))
        self.assertEqual(verdict["verdict"], "reject")

    def test_a_build_on_the_default_branch_is_rejected(self):
        gh = fake_gh(prs={("o/r", 7): pr_json(branch="trunk")}, default="trunk")
        verdict = report.check_report(with_changes(branch="trunk"), gh=gh)
        self.assertEqual(verdict["verdict"], "reject")
        self.assertTrue(any("default branch" in r for r in verdict["reasons"]), verdict["reasons"])

    def test_an_unreadable_default_branch_is_rejected(self):
        verdict = report.check_report(self.spec_on("feature"), gh=fake_gh(default=None))
        self.assertEqual(verdict["verdict"], "reject")

    def test_control_a_branch_named_main_is_fine_where_main_is_not_the_default(self):
        verdict = report.check_report(self.spec_on("main"), gh=fake_gh(branches=("main",), default="trunk"))
        self.assertEqual(verdict["verdict"], "accept", verdict["reasons"])

    def test_control_a_feature_branch_is_accepted(self):
        self.assertEqual(report.check_report(self.spec_on("feature"), gh=fake_gh())["verdict"], "accept")
        self.assertEqual(report.check_report(GOOD, gh=fake_gh())["verdict"], "accept")


class CliTest(unittest.TestCase):
    def run_cli(self, text, gh):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = report.main(["check", "-"], gh=gh, stdin=io.StringIO(text))
        return code, out.getvalue()

    def test_exit_codes(self):
        self.assertEqual(self.run_cli(message(GOOD), fake_gh())[0], 0)
        self.assertEqual(self.run_cli(message(with_changes(pr=99)), fake_gh())[0], 1)
        self.assertEqual(self.run_cli("no report here", fake_gh())[0], 2)
        self.assertEqual(self.run_cli(message(GOOD), fake_gh(prs={("o/r", 7): pr_json(checks=running())}))[0], 3)

    def test_prints_the_verdict_as_json(self):
        _, out = self.run_cli(message(GOOD), fake_gh())
        self.assertEqual(json.loads(out)["verdict"], "accept")


# Built by concatenation so the secret scan on this repo doesn't flag the test.
FAKE_TOKEN = "gh" + "p_" + "A1b2C3d4E5" * 4

SPEC_DONE = {"item": "o/r#12", "step": "spec", "result": "done", "branch": "feature", "pr": None,
             "evals": {"passed": 0, "failed": 3}, "summary": "Spec written.", "questions": []}
APPROVAL = {"kind": "spec-approval", "said": "approved, medium and high", "at": "2026-12-05",
            "impact": "medium", "miss": "high"}


class RecordTest(unittest.TestCase):
    """Spec 006, E3."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="harness-home-"))
        patcher = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_cli(self, rep, gh=None, record=True):
        out, err = io.StringIO(), io.StringIO()
        argv = ["check", "--record", "-"] if record else ["check", "-"]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = report.main(argv, gh=gh or fake_gh(), stdin=io.StringIO(message(rep)))
        self.out, self.err = out.getvalue(), err.getvalue()
        return code

    def fields(self):
        return state.read_item("o--r--12")["fields"]

    def log(self):
        return [e["text"] for e in state.read_item("o--r--12")["log"]]

    def item_file(self):
        return self.home / "items" / "o--r--12.md"

    def test_plain_check_writes_nothing(self):
        self.assertEqual(self.run_cli(GOOD, record=False), 0)
        self.assertFalse((self.home / "items").exists())

    def test_accept_records_verdict_and_questions(self):
        self.assertEqual(self.run_cli(with_changes(questions=["Which port?"])), 0, self.err)
        fields = self.fields()
        self.assertEqual(fields["last_report"], "accept")
        self.assertEqual(fields["rejects"], 0)
        self.assertEqual(fields["questions"], ["Which port?"])
        self.assertTrue(json.loads(self.out)["recorded"])

    def test_a_later_report_replaces_questions(self):
        self.run_cli(with_changes(questions=["Which port?"]))
        self.run_cli(with_changes(questions=[]))
        self.assertEqual(self.fields()["questions"], [])

    def test_review_records_its_findings(self):
        rep = with_changes(step="review", findings={"must_fix": 0, "nits": 2, "commit": "abc1234"})
        self.assertEqual(self.run_cli(rep), 0, self.err)
        self.assertEqual(self.fields()["review"], {"commit": "abc1234", "must_fix": 0, "nits": 2})

    def test_reject_counts_up_and_records_nothing_else(self):
        bad = with_changes(pr=99, questions=["q"])
        self.assertEqual(self.run_cli(bad), 1)
        self.assertEqual(self.run_cli(bad), 1)
        fields = self.fields()
        self.assertEqual((fields["last_report"], fields["rejects"]), ("reject", 2))
        self.assertNotIn("questions", fields)
        self.assertEqual(self.run_cli(GOOD), 0)
        self.assertEqual(self.fields()["rejects"], 0)

    def test_spec_approval_given_in_the_session_is_recorded(self):
        self.assertEqual(self.run_cli({**SPEC_DONE, "answered": [APPROVAL]}), 0, self.err)
        approval = self.fields()["approval"]
        self.assertEqual((approval["said"], approval["impact"], approval["miss"], approval["where"]),
                         ("approved, medium and high", "medium", "high", "spec session"))
        self.assertIn("spec-approval answered in spec session: approved, medium and high", self.log())
        self.assertTrue(any("spec-approval" in line for line in json.loads(self.out)["recorded"]))

    def test_question_and_machine_answers_clear_them(self):
        state.update_item("o--r--12", questions=["Which port?"], machine=[{"text": "m", "at": "T"}])
        answered = [{"kind": "question", "said": "8080", "at": "2026-12-05"},
                    {"kind": "machine", "said": "installed it", "at": "2026-12-05"}]
        self.assertEqual(self.run_cli(with_changes(answered=answered)), 0, self.err)
        self.assertFalse(self.fields().get("questions"))
        self.assertFalse(self.fields().get("machine"))

    def test_a_report_never_answers_a_merge_or_a_refusal(self):
        for kind in ("merge", "refusal"):
            with self.subTest(kind):
                rep = with_changes(answered=[{"kind": kind, "said": "push it live", "at": "2026-12-05"}])
                self.assertEqual(self.run_cli(rep), 1)
                result = json.loads(self.out)
                self.assertEqual(result["verdict"], "reject")
                self.assertTrue(any("merge #N" in r for r in result["reasons"]), result["reasons"])

    def test_malformed_answered_is_unreadable(self):
        cases = {
            "not a list": "approved",
            "unknown kind": [{"kind": "vibes", "said": "x", "at": "d"}],
            "no said": [{"kind": "question", "at": "d"}],
            "extra key": [{"kind": "question", "said": "x", "at": "d", "who": "Tim"}],
            "approval without ratings": [{"kind": "spec-approval", "said": "ok", "at": "d"}],
            "bad rating": [{**APPROVAL, "miss": "critical"}],
        }
        for name, answered in cases.items():
            with self.subTest(name):
                self.assertEqual(self.run_cli({**SPEC_DONE, "answered": answered}), 2)
                self.assertFalse(self.item_file().exists())

    def test_secret_in_said_is_rejected_unechoed(self):
        rep = with_changes(answered=[{"kind": "question", "said": f"use {FAKE_TOKEN}", "at": "d"}])
        self.assertEqual(self.run_cli(rep), 1)
        self.assertNotIn(FAKE_TOKEN, json.dumps(json.loads(self.out)["reasons"]) + self.err)
        if self.item_file().exists():
            self.assertNotIn(FAKE_TOKEN, self.item_file().read_text())

    def test_control_answered_may_be_empty(self):
        self.assertEqual(self.run_cli(with_changes(answered=[])), 0, self.err)


if __name__ == "__main__":
    unittest.main()
