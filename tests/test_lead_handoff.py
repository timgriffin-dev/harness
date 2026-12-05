"""Tests for lead/handoff.py. Run: python3 -m unittest tests/test_lead_handoff.py

Spec 004, evals E1 to E4: the handoff a lead writes at `wrap` is checked before
it is written, written safely, and whether it is unread is worked out from
`log.md` lines alone.

Spec 006, eval E6 (HandoffGatesTest): gates brief.py works out are refused in
the handoff; machine gates are still written.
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
import state  # noqa: E402

try:
    import handoff  # noqa: E402
except ImportError:  # not built yet: every test fails with a clear message
    handoff = None

GOOD = """# Handoff

## Sessions in flight
- o/r#12 build, session local_abc: check its report with report.py; expect a PR with green CI

## Open gates
- o/r#7 merge: PR #9 is green in Review, waiting on Tim's word
- o/s#3 spec-approval: spec 004 with proposed risk ratings

## Decisions owed
- none

## What Tim said today
- o/s goes before o/r this week

## Warnings
- none

## Next action
- check o/r#12's report when it lands
"""

SESSION_VAR = "CLAUDE_CODE_SESSION_ID"
WRITTEN = "handoff written by lead-a"

# Built by concatenation so the secret scan on this repo doesn't flag the test.
FAKE_TOKEN = "gh" + "p_" + "A1b2C3d4E5" * 4


def log_lines(home):
    path = home / "log.md"
    if not path.exists():
        return []
    return [line.split(" ", 2)[2] for line in path.read_text().splitlines() if line.startswith("- ")]


def write_log(home, *texts):
    lines = ["# lead log", ""] + [f"- 2026-12-05T10:00:{i:02d}+00:00 {t}" for i, t in enumerate(texts)]
    (home / "log.md").write_text("\n".join(lines) + "\n")


class HandoffTestCase(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(handoff, "lead/handoff.py doesn't exist yet")
        self.home = Path(tempfile.mkdtemp(prefix="harness-home-"))
        patcher = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.home), SESSION_VAR: "lead-a"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.drafts = Path(tempfile.mkdtemp(prefix="harness-drafts-"))

    def draft(self, text):
        path = self.drafts / "draft.md"
        path.write_text(text)
        return str(path)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = handoff.main(list(argv))
        self.out, self.err = out.getvalue(), err.getvalue()
        return code

    def result(self):
        return json.loads(self.out)

    def handoff_file(self):
        return self.home / "handoff.md"


class GoodDraftTest(HandoffTestCase):
    """E1: a valid draft is written exactly and logged once."""

    def test_writes_the_draft_and_logs_written(self):
        self.assertEqual(self.run_cli("write", self.draft(GOOD)), 0)
        self.assertEqual(self.result()["outcome"], "written")
        self.assertEqual(self.result()["lines"], len(GOOD.splitlines()))
        self.assertFalse(self.result()["replaced_unread"])
        self.assertEqual(self.handoff_file().read_text(), GOOD)
        self.assertEqual(log_lines(self.home), [WRITTEN])

    def test_status_after_write_is_unread_with_its_time(self):
        self.run_cli("write", self.draft(GOOD))
        status = handoff.status()
        self.assertEqual(status["state"], "unread")
        self.assertTrue(status["written_at"])
        self.assertIsNone(status["read_at"])
        self.assertEqual(handoff.unread()["text"], GOOD)

    def test_second_write_over_an_unread_handoff_says_so(self):
        self.run_cli("write", self.draft(GOOD))
        newer = GOOD.replace("- none\n\n## What", "- o/r#12 retry or drop?\n\n## What")
        self.assertEqual(self.run_cli("write", self.draft(newer)), 0)
        self.assertTrue(self.result()["replaced_unread"])
        self.assertEqual(self.handoff_file().read_text(), newer)
        self.assertEqual(log_lines(self.home), [WRITTEN, WRITTEN])

    def test_write_after_a_read_does_not_say_replaced_unread(self):
        self.run_cli("write", self.draft(GOOD))
        handoff.mark_read()
        self.run_cli("write", self.draft(GOOD))
        self.assertFalse(self.result()["replaced_unread"])
        self.assertEqual(handoff.status()["state"], "unread")


class RefuseTest(HandoffTestCase):
    """E2: a draft that breaks a rule is refused and nothing is written."""

    BAD = {
        "too long": GOOD + "".join(f"- line {i}\n" for i in range(80)),
        "missing section": GOOD.replace("## Warnings\n- none\n\n", ""),
        "empty section": GOOD.replace("## Decisions owed\n- none\n", "## Decisions owed\n"),
        "secret": GOOD.replace("- none\n\n## Next", f"- token {FAKE_TOKEN}\n\n## Next"),
        "session without item": GOOD.replace("- o/r#12 build, session", "- build, session"),
        "gate without item": GOOD.replace("- o/r#7 merge:", "- merge:"),
        "gate of unknown kind": GOOD.replace("- o/r#7 merge:", "- o/r#7 vibes:"),
        "secret as gate kind": GOOD.replace("- o/r#7 merge:", f"- o/r#7 {FAKE_TOKEN}:"),
        "indented gate without item": GOOD.replace("waiting on Tim's word\n", "waiting on Tim's word\n  - merge: and another\n"),
        "indented session without item": GOOD.replace("green CI\n", "green CI\n    - build, session local_def\n"),
    }

    def assert_refused(self, text):
        self.assertEqual(self.run_cli("write", self.draft(text)), 1)
        self.assertEqual(self.result()["outcome"], "refused")
        self.assertTrue(self.result()["reasons"])

    def test_each_bad_draft_is_refused_and_writes_nothing(self):
        for name, text in self.BAD.items():
            with self.subTest(case=name):
                self.assert_refused(text)
                self.assertFalse(self.handoff_file().exists())
                self.assertEqual(log_lines(self.home), [])

    def test_reasons_name_the_problem(self):
        expectations = {"too long": "80", "missing section": "Warnings", "empty section": "Decisions owed",
                        "secret": "line", "gate of unknown kind": "line 7",
                        "indented gate without item": "line 8", "indented session without item": "line 5"}
        for name, needle in expectations.items():
            with self.subTest(case=name):
                self.run_cli("write", self.draft(self.BAD[name]))
                self.assertIn(needle, " ".join(self.result()["reasons"]))

    def test_secret_is_never_echoed(self):
        for name in ("secret", "secret as gate kind"):
            with self.subTest(case=name):
                self.run_cli("write", self.draft(self.BAD[name]))
                self.assertNotIn(FAKE_TOKEN, self.out + self.err)

    def test_reasons_never_quote_the_draft(self):
        # Reasons carry line numbers and fixed wording only, never text from the draft.
        self.run_cli("write", self.draft(self.BAD["gate of unknown kind"]))
        self.assertNotIn("vibes", self.out + self.err)

    def test_refusal_keeps_an_older_handoff(self):
        self.run_cli("write", self.draft(GOOD))
        self.assert_refused(self.BAD["missing section"])
        self.assertEqual(self.handoff_file().read_text(), GOOD)
        self.assertEqual(log_lines(self.home), [WRITTEN])

    def test_control_the_good_draft_and_none_sections_pass(self):
        # Control: the draft every bad case is made from is written, so the
        # refusals above come from the change, not from a checker that refuses everything.
        self.assertEqual(self.run_cli("write", self.draft(GOOD)), 0)
        empty_day = GOOD.replace(
            "- o/r#12 build, session local_abc: check its report with report.py; expect a PR with green CI",
            "- none")
        self.assertEqual(self.run_cli("write", self.draft(empty_day)), 0)
        self.assertEqual(self.run_cli("write", self.draft(empty_day.replace("- none", "- None"))), 0)
        nested = GOOD.replace("green CI\n", "green CI\n  - o/r#12 also check the preview\n")
        self.assertEqual(self.run_cli("write", self.draft(nested)), 0)


class StatusTest(HandoffTestCase):
    """E3: unread or not comes from log.md alone, by line order."""

    def state_for(self, *texts):
        write_log(self.home, *texts)
        return handoff.status()["state"]

    def test_no_log_is_none(self):
        self.assertEqual(handoff.status(),
                         {"state": "none", "written_at": None, "written_by": None, "read_at": None})

    def test_cases(self):
        cases = {
            ("handoff written",): "unread",
            ("handoff written", "handoff read"): "read",
            ("handoff written", "handoff read", "handoff written"): "unread",
            ("handoff read",): "none",
            ("project o--r updated",): "none",
            ("handoff written", "project o--r updated"): "unread",
            ("handoff written", "project o--r updated", "handoff read"): "read",
        }
        for texts, expected in cases.items():
            with self.subTest(log=texts):
                self.assertEqual(self.state_for(*texts), expected)

    def test_times_come_from_the_lines(self):
        write_log(self.home, "handoff written", "handoff read")
        status = handoff.status()
        self.assertEqual(status["written_at"], "2026-12-05T10:00:00+00:00")
        self.assertEqual(status["read_at"], "2026-12-05T10:00:01+00:00")

    def test_mark_read_appends_one_line_and_only_when_unread(self):
        write_log(self.home, "handoff written")
        handoff.mark_read()
        handoff.mark_read()
        self.assertEqual(log_lines(self.home), ["handoff written", "handoff read"])

    def test_writer_comes_from_the_line(self):
        write_log(self.home, "handoff written by lead-b")
        self.assertEqual(handoff.status()["written_by"], "lead-b")
        self.assertEqual(handoff.status()["state"], "unread")
        write_log(self.home, "handoff written")
        self.assertIsNone(handoff.status()["written_by"])

    def test_missing_handoff_file_says_to_write_again(self):
        write_log(self.home, "handoff written by lead-a")
        with self.assertRaises(state.StateError) as caught:
            handoff.unread()
        self.assertIn("handoff.py write", str(caught.exception))

    def test_unread_is_none_when_read(self):
        self.handoff_file().write_text(GOOD)
        write_log(self.home, "handoff written", "handoff read")
        self.assertIsNone(handoff.unread())


class SafeWriteTest(HandoffTestCase):
    """E4: a crash mid-write leaves the old handoff and log intact."""

    def setUp(self):
        super().setUp()
        self.run_cli("write", self.draft(GOOD))
        self.before = (self.handoff_file().read_bytes(), (self.home / "log.md").read_bytes())
        self.newer = GOOD.replace("- none\n\n## Next", "- watch o/r CI\n\n## Next")

    def leftovers(self):
        return [p.name for p in self.home.iterdir() if p.name.endswith(".tmp")]

    def test_crash_before_swap_leaves_both_files(self):
        with mock.patch.object(state.os, "replace", side_effect=OSError("power cut")), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                code = handoff.main(["write", self.draft(self.newer)])
            except OSError:
                code = 2
        self.assertEqual(code, 2)
        self.assertEqual((self.handoff_file().read_bytes(), (self.home / "log.md").read_bytes()), self.before)
        self.assertEqual(self.leftovers(), [])

    def test_control_a_normal_write_changes_both(self):
        self.assertEqual(self.run_cli("write", self.draft(self.newer)), 0)
        self.assertNotEqual(self.handoff_file().read_bytes(), self.before[0])
        self.assertNotEqual((self.home / "log.md").read_bytes(), self.before[1])


class CliTest(HandoffTestCase):
    def test_status_prints_json(self):
        self.assertEqual(self.run_cli("status"), 0)
        self.assertEqual(self.result()["state"], "none")

    def test_missing_draft_exits_2(self):
        self.assertEqual(self.run_cli("write", str(self.drafts / "nope.md")), 2)
        self.assertFalse(self.handoff_file().exists())

    def test_write_records_the_session_and_the_flag_overrides_it(self):
        self.assertEqual(self.run_cli("write", self.draft(GOOD)), 0)
        self.assertEqual(self.run_cli("write", "--session", "lead-z", self.draft(GOOD)), 0)
        self.assertEqual(log_lines(self.home), [WRITTEN, "handoff written by lead-z"])

    def test_write_with_no_session_exits_2_and_writes_nothing(self):
        with mock.patch.dict(os.environ, {SESSION_VAR: ""}):
            self.assertEqual(self.run_cli("write", self.draft(GOOD)), 2)
        self.assertFalse(self.handoff_file().exists())
        self.assertEqual(log_lines(self.home), [])

    def test_unreadable_log_exits_2_without_a_traceback(self):
        (self.home / "log.md").mkdir()
        self.assertEqual(self.run_cli("status"), 2)
        self.assertNotIn("Traceback", self.err)

    def test_exit_codes(self):
        self.assertEqual(self.run_cli("write", self.draft(GOOD)), 0)
        self.assertEqual(self.run_cli("write", self.draft("# Handoff\n")), 1)


class HandoffGatesTest(HandoffTestCase):
    """Spec 006, E6: gates brief.py works out stay out of the handoff; machine gates stay in."""

    MACHINE = GOOD.replace("- o/r#7 merge: PR #9 is green in Review, waiting on Tim's word\n"
                           "- o/s#3 spec-approval: spec 004 with proposed risk ratings\n",
                           "- o/r#7 machine: install the plugin on the laptop\n")

    def test_computed_kinds_are_refused_with_the_fixed_reason(self):
        for kind in ("spec-approval", "merge", "question", "refusal"):
            with self.subTest(kind=kind):
                text = self.MACHINE.replace("- o/r#7 machine:", f"- o/r#7 {kind}:")
                self.assertEqual(self.run_cli("write", self.draft(text)), 1)
                reasons = " ".join(self.result()["reasons"])
                self.assertIn(f"brief.py works out {kind} gates; leave them out of the handoff", reasons)
                self.assertFalse(self.handoff_file().exists())

    def test_control_machine_gates_are_written(self):
        self.assertEqual(self.run_cli("write", self.draft(self.MACHINE)), 0, self.out + self.err)
        self.assertEqual(self.handoff_file().read_text(), self.MACHINE)


if __name__ == "__main__":
    unittest.main()
