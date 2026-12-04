"""Tests for lead/report.py. Run: python3 -m unittest tests/test_lead_report.py

Spec 001, eval E4: the report checker accepts a true report and rejects one whose
PR doesn't exist or whose CI is red.
"""

import contextlib
import copy
import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lead"))
import report  # noqa: E402
import facts  # noqa: E402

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


def fake_gh(prs=None, branches=("feature",)):
    """A stand-in for `gh`: prs maps (repo, number) to a PR's JSON."""
    prs = prs if prs is not None else {("o/r", 7): pr_json()}

    def gh(args):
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


def pr_json(number=7, state="OPEN", branch="feature", closes=(12,), checks=None):
    return {
        "number": number,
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
        spec_report = with_changes(step="spec", pr=None, branch="spec-branch")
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


if __name__ == "__main__":
    unittest.main()
