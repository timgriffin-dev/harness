"""Tests for lead/gates.py and the refusals move.py and merge.py record (spec 006).

Run: python3 -m unittest tests/test_lead_gates.py

E1 (ComputeTest): gates.compute opens each of the five gate kinds from facts
and item-file fields, closes each when its record is there, and stays quiet
for quiet items (control).
E2 (CliTest): gates.py answer and open record Tim's answers in the item file,
refuse merge, unknown or computed kinds, missing ratings, empty or secret text,
and write nothing when they refuse.
E4 (RefusalRecordTest): move.py and merge.py record a non-transient refusal in
the item file, not a transient-only one, and clear it on a later success.

Every test uses a temp $HARNESS_HOME; none touches the real ~/.harness.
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
sys.path.insert(0, str(Path(__file__).resolve().parent))
import state  # noqa: E402

try:
    import gates  # noqa: E402
except ImportError:  # not built yet: every test fails with a clear message
    gates = None

import test_lead_merge  # noqa: E402
import test_lead_move  # noqa: E402

KINDS = ["spec-approval", "merge", "question", "refusal", "machine"]

# Built by concatenation so the secret scan on this repo doesn't flag the test.
FAKE_TOKEN = "gh" + "p_" + "A1b2C3d4E5" * 4
HEAD = "abc1234def5678"


def item(number, stage="Idea", pr=None, repo="o/r", state_="OPEN"):
    return {"board_item_id": f"PVTI_{number}", "kind": "issue", "repo": repo, "number": number,
            "title": f"Item {number}", "url": "u", "stage": stage, "labels": [], "state": state_, "pr": pr}


def pr(number=7, state_="OPEN", ci="pass", draft=False, head=HEAD):
    return {"number": number, "url": "u", "state": state_, "draft": draft, "branch": "b", "ci": ci, "head": head}


def draft_item():
    return {"board_item_id": "D", "kind": "draft", "repo": None, "number": None, "title": "Note",
            "url": None, "stage": "Spec", "labels": [], "state": None, "pr": None}


def facts(*items):
    return {"project": "o/1", "fetched_at": "T", "counts": {}, "items": list(items)}


APPROVED = {"approval": {"said": "approved, medium/high", "at": "2026-12-05", "where": "lead",
                         "impact": "medium", "miss": "high"}}
CLEAN = {"review": {"commit": HEAD[:7], "must_fix": 0, "nits": 2}}


class GatesTestCase(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(gates, "lead/gates.py doesn't exist yet")


class ComputeTest(GatesTestCase):
    """E1."""

    def compute(self, *items, fields=None):
        return gates.compute(facts(*items), fields or {})

    def kinds(self, *items, fields=None):
        return [(g["item"], g["kind"]) for g in self.compute(*items, fields=fields)]

    def test_control_quiet_items_give_no_gates(self):
        self.assertEqual(self.compute(item(1, "Idea"), item(2, "Build", pr=pr(ci="pending")),
                                      item(3, "Done", pr=pr(state_="MERGED")), draft_item()), [])

    def test_gate_shape(self):
        result = self.compute(item(1, "Spec"))
        self.assertEqual(len(result), 1)
        self.assertEqual(set(result[0]), {"item", "kind", "detail"})
        self.assertEqual(result[0]["item"], "o/r#1")
        self.assertTrue(result[0]["detail"])

    # spec-approval
    def test_spec_stage_without_approval_is_a_gate(self):
        self.assertEqual(self.kinds(item(1, "Spec")), [("o/r#1", "spec-approval")])

    def test_approval_with_both_ratings_closes_it(self):
        self.assertEqual(self.kinds(item(1, "Spec"), fields={"o/r#1": APPROVED}), [])

    def test_approval_missing_a_rating_keeps_it_open(self):
        partial = {"approval": {**APPROVED["approval"], "miss": None}}
        self.assertEqual(self.kinds(item(1, "Spec"), fields={"o/r#1": partial}), [("o/r#1", "spec-approval")])

    def test_spec_approval_only_in_spec_stage(self):
        self.assertEqual(self.kinds(item(1, "Build")), [])

    def test_drafts_have_no_gates(self):
        self.assertEqual(self.compute(draft_item()), [])

    # merge
    def test_green_review_with_clean_review_of_head_is_a_merge_gate(self):
        result = self.compute(item(1, "Review", pr=pr()), fields={"o/r#1": CLEAN})
        self.assertEqual([(g["item"], g["kind"]) for g in result], [("o/r#1", "merge")])
        self.assertIn("#7", result[0]["detail"])

    def test_no_merge_gate_without_a_clean_review_of_the_head(self):
        cases = {
            "no review": {},
            "older head": {"review": {"commit": "fff9999", "must_fix": 0, "nits": 0}},
            "must-fix": {"review": {"commit": HEAD[:7], "must_fix": 1, "nits": 0}},
        }
        for name, fields in cases.items():
            with self.subTest(name):
                self.assertEqual(self.kinds(item(1, "Review", pr=pr()), fields={"o/r#1": fields}), [])

    def test_no_merge_gate_unless_green_open_and_ready(self):
        cases = {
            "ci pending": pr(ci="pending"),
            "ci red": pr(ci="fail"),
            "no ci": pr(ci="none"),
            "draft": pr(draft=True),
            "merged": pr(state_="MERGED"),
        }
        for name, p in cases.items():
            with self.subTest(name):
                self.assertEqual(self.kinds(item(1, "Review", pr=p), fields={"o/r#1": CLEAN}), [])

    def test_merge_gate_only_in_review(self):
        self.assertEqual(self.kinds(item(1, "Build", pr=pr()), fields={"o/r#1": CLEAN}), [])

    # question
    def test_open_questions_are_gates_in_any_stage(self):
        result = self.compute(item(1, "Build"), fields={"o/r#1": {"questions": ["Which port?"]}})
        self.assertEqual([(g["item"], g["kind"]) for g in result], [("o/r#1", "question")])
        self.assertIn("Which port?", result[0]["detail"])

    def test_control_no_questions_no_gate(self):
        self.assertEqual(self.kinds(item(1, "Build"), fields={"o/r#1": {"questions": []}}), [])

    # refusal
    def test_recorded_refusal_is_a_gate(self):
        refusal = {"refusal": {"script": "move", "at": "T", "reasons": ["CI is red on PR #7"]}}
        result = self.compute(item(1, "Build"), fields={"o/r#1": refusal})
        self.assertEqual([g["kind"] for g in result], ["refusal"])
        self.assertIn("CI is red on PR #7", result[0]["detail"])

    def test_two_report_rejects_in_a_row_is_a_gate_one_is_not(self):
        self.assertEqual(self.kinds(item(1, "Build"), fields={"o/r#1": {"rejects": 1}}), [])
        self.assertEqual(self.kinds(item(1, "Build"), fields={"o/r#1": {"rejects": 2}}), [("o/r#1", "refusal")])

    # machine
    def test_open_machine_entries_are_gates(self):
        machine = {"machine": [{"text": "install the plugin on the laptop", "at": "T"}]}
        self.assertEqual(self.kinds(item(1, "Done", state_="CLOSED"), fields={"o/r#1": machine}),
                         [("o/r#1", "machine")])

    # order
    def test_board_order_then_kind_order(self):
        fields = {"o/r#2": {**CLEAN, "questions": ["q"], "rejects": 2,
                            "machine": [{"text": "m", "at": "T"}]}}
        result = self.kinds(item(2, "Review", pr=pr()), item(1, "Spec"), fields=fields)
        self.assertEqual(result, [("o/r#2", "merge"), ("o/r#2", "question"), ("o/r#2", "refusal"),
                                  ("o/r#2", "machine"), ("o/r#1", "spec-approval")])

    def test_fields_of_items_not_on_the_board_are_ignored(self):
        self.assertEqual(self.kinds(item(1, "Idea"), fields={"o/r#9": {"questions": ["q"]}}), [])


class CliTest(GatesTestCase):
    """E2."""

    def setUp(self):
        GatesTestCase.setUp(self)
        self.home = Path(tempfile.mkdtemp(prefix="harness-home-"))
        patcher = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        (self.home / "config.json").write_text(json.dumps({"owner": "o", "project": "1", "repos": {"o/r": "~/r"}}))

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = gates.main(list(argv))
        self.out, self.err = out.getvalue(), err.getvalue()
        return code

    def fields(self):
        return state.read_item("o--r--1")["fields"]

    def log(self):
        return [e["text"] for e in state.read_item("o--r--1")["log"]]

    def item_file(self):
        return self.home / "items" / "o--r--1.md"

    def test_spec_approval_records_words_and_ratings(self):
        code = self.run_cli("answer", "o/r#1", "spec-approval", "--said", "approved, go",
                            "--impact", "medium", "--miss", "high")
        self.assertEqual(code, 0, self.err)
        approval = self.fields()["approval"]
        self.assertEqual((approval["said"], approval["where"], approval["impact"], approval["miss"]),
                         ("approved, go", "lead", "medium", "high"))
        self.assertTrue(approval["at"])
        self.assertEqual(self.log(), ["spec-approval answered in lead: approved, go"])

    def test_spec_approval_needs_both_valid_ratings(self):
        cases = {
            "no ratings": [],
            "no miss": ["--impact", "medium"],
            "bad impact": ["--impact", "huge", "--miss", "low"],
            "bad miss": ["--impact", "low", "--miss", "critical"],
        }
        for name, extra in cases.items():
            with self.subTest(name):
                self.assertEqual(self.run_cli("answer", "o/r#1", "spec-approval", "--said", "ok", *extra), 1)
                self.assertEqual(json.loads(self.out)["outcome"], "refused")
                self.assertFalse(self.item_file().exists())

    def test_question_answer_clears_questions(self):
        state.update_item("o--r--1", questions=["Which port?"])
        self.assertEqual(self.run_cli("answer", "o/r#1", "question", "--said", "8080"), 0, self.err)
        self.assertFalse(self.fields().get("questions"))
        self.assertIn("question answered in lead: 8080", self.log())

    def test_refusal_answer_clears_refusal_and_rejects(self):
        state.update_item("o--r--1", refusal={"script": "move", "at": "T", "reasons": ["x"]}, rejects=2)
        self.assertEqual(self.run_cli("answer", "o/r#1", "refusal", "--said", "drop it"), 0, self.err)
        self.assertFalse(self.fields().get("refusal"))
        self.assertFalse(self.fields().get("rejects"))

    def test_open_and_answer_a_machine_gate(self):
        self.assertEqual(self.run_cli("open", "o/r#1", "machine", "--text", "install on the laptop"), 0, self.err)
        self.assertEqual([m["text"] for m in self.fields()["machine"]], ["install on the laptop"])
        self.assertEqual(self.run_cli("answer", "o/r#1", "machine", "--said", "done it"), 0, self.err)
        self.assertFalse(self.fields().get("machine"))

    def test_merge_is_never_answered_here(self):
        self.assertEqual(self.run_cli("answer", "o/r#1", "merge", "--said", "merge it"), 1)
        reasons = " ".join(json.loads(self.out)["reasons"])
        self.assertIn("merge.py", reasons)
        self.assertFalse(self.item_file().exists())

    def test_refusals_write_nothing(self):
        cases = {
            "unknown kind": ["answer", "o/r#1", "vibes", "--said", "ok"],
            "open a computed kind": ["open", "o/r#1", "question", "--text", "x"],
            "open spec-approval": ["open", "o/r#1", "spec-approval", "--text", "x"],
            "empty said": ["answer", "o/r#1", "question", "--said", "  "],
            "empty text": ["open", "o/r#1", "machine", "--text", ""],
        }
        for name, argv in cases.items():
            with self.subTest(name):
                self.assertEqual(self.run_cli(*argv), 1, self.err)
                self.assertEqual(json.loads(self.out)["outcome"], "refused")
                self.assertFalse(self.item_file().exists())

    def test_secret_text_is_refused_and_never_echoed(self):
        for argv in (["answer", "o/r#1", "question", "--said", f"token {FAKE_TOKEN}"],
                     ["open", "o/r#1", "machine", "--text", f"use {FAKE_TOKEN}"]):
            with self.subTest(argv[0]):
                self.assertEqual(self.run_cli(*argv), 1)
                self.assertNotIn(FAKE_TOKEN, self.out + self.err)
                self.assertFalse(self.item_file().exists())

    def test_state_set_refuses_gate_fields(self):
        # Review of PR #30: `state.py set` must not open or close a gate behind gates.py's back.
        for field, value in {"approval": '{"said": "ok", "impact": "low", "miss": "low"}',
                             "review": '{"commit": "abc1234", "must_fix": 0, "nits": 0}',
                             "questions": "[]", "refusal": "null", "rejects": "0", "machine": "[]"}.items():
            with self.subTest(field):
                err = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    code = state.main(["set", "o--r--1", f"{field}={value}"])
                self.assertEqual(code, 2)
                self.assertIn(field, err.getvalue())
                self.assertFalse(self.item_file().exists())
        # Control: other fields still go through set.
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(state.main(["set", "o--r--1", "stage=Build"]), 0)

    def test_bad_item_exits_2(self):
        self.assertEqual(self.run_cli("answer", "not-an-item", "question", "--said", "x"), 2)
        self.assertFalse((self.home / "items").exists())


class RefusalRecordTest(GatesTestCase):
    """E4: move.py and merge.py record refusals lead can't resolve, and clear them on success."""

    def setUp(self):
        GatesTestCase.setUp(self)
        self.home = tempfile.mkdtemp(prefix="harness-home-")
        patcher = mock.patch.dict(os.environ, {"HARNESS_HOME": self.home})
        patcher.start()
        self.addCleanup(patcher.stop)

    def refusal(self):
        return state.read_item("o--r--12")["fields"].get("refusal")

    def test_move_records_a_non_transient_refusal(self):
        import move
        result = move.move("me", "1", "o/r#12", "Review", gh=test_lead_move.FakeGh(pr_state="OPEN", checks=test_lead_move.RED))
        self.assertEqual(result["outcome"], "refused")
        refusal = self.refusal()
        self.assertEqual(refusal["script"], "move")
        self.assertEqual(refusal["reasons"], result["reasons"])

    def test_move_does_not_record_ci_still_running(self):
        import move
        result = move.move("me", "1", "o/r#12", "Review",
                           gh=test_lead_move.FakeGh(pr_state="OPEN", checks=test_lead_move.RUNNING))
        self.assertEqual(result["outcome"], "refused")
        self.assertIsNone(self.refusal())
        # Control: the refusal is still logged, as today.
        self.assertTrue(any("refused" in e["text"] for e in state.read_item("o--r--12")["log"]))

    def test_move_success_clears_it(self):
        import move
        move.move("me", "1", "o/r#12", "Review", gh=test_lead_move.FakeGh(pr_state="OPEN", checks=test_lead_move.RED))
        self.assertIsNotNone(self.refusal())
        result = move.move("me", "1", "o/r#12", "Review", gh=test_lead_move.FakeGh(pr_state="OPEN"))
        self.assertEqual(result["outcome"], "moved")
        self.assertIsNone(self.refusal())

    def test_merge_records_a_conflict(self):
        import merge
        result = merge.merge("me", "1", "o/r#12", gh=test_lead_merge.FakeGh(mergeable="CONFLICTING"))
        self.assertEqual(result["outcome"], "refused")
        self.assertEqual(self.refusal()["script"], "merge")

    def test_merge_does_not_record_transient_reasons(self):
        import merge
        for name, gh in {"ci running": test_lead_merge.FakeGh(checks=test_lead_merge.RUNNING),
                         "mergeability unknown": test_lead_merge.FakeGh(mergeable="UNKNOWN")}.items():
            with self.subTest(name):
                self.assertEqual(merge.merge("me", "1", "o/r#12", gh=gh)["outcome"], "refused")
                self.assertIsNone(self.refusal())

    def test_merge_success_clears_it(self):
        import merge
        merge.merge("me", "1", "o/r#12", gh=test_lead_merge.FakeGh(mergeable="CONFLICTING"))
        self.assertIsNotNone(self.refusal())
        self.assertEqual(merge.merge("me", "1", "o/r#12", gh=test_lead_merge.FakeGh())["outcome"], "merged")
        self.assertIsNone(self.refusal())


if __name__ == "__main__":
    unittest.main()
