"""Tests for lead/state.py. Run: python3 -m unittest tests/test_lead_state.py

Spec 001, eval E6: item files are written safely. A write that fails halfway
leaves the old file intact.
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
import state  # noqa: E402


class StateTestCase(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="harness-home-"))
        patcher = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def items_dir(self):
        return self.home / "items"

    def leftovers(self):
        return [p.name for p in self.items_dir().iterdir() if not p.name.endswith(".md")]


class ItemIdTest(StateTestCase):
    def test_issue_id(self):
        self.assertEqual(state.item_id("owner/repo", 12), "owner--repo--12")

    def test_bad_ids_are_refused(self):
        for bad in ("../escape", "a/b", "", "owner--repo--x/../../y", ".hidden"):
            with self.subTest(bad=bad), self.assertRaises(state.StateError):
                state.path_for(bad)

    def test_good_id_stays_inside_items_dir(self):
        self.assertEqual(state.path_for("owner--repo--12").parent, self.items_dir())


class ReadWriteTest(StateTestCase):
    def test_missing_item_reads_as_empty_fields_and_log(self):
        item = state.read_item("o--r--1")
        self.assertEqual(item, {"fields": {}, "log": []})

    def test_update_then_read_round_trips(self):
        state.update_item("o--r--1", stage="Build", branch="feature")
        state.update_item("o--r--1", pr=7)
        fields = state.read_item("o--r--1")["fields"]
        self.assertEqual(fields["stage"], "Build")
        self.assertEqual(fields["branch"], "feature")
        self.assertEqual(fields["pr"], 7)
        self.assertIn("updated_at", fields)

    def test_unknown_field_is_refused(self):
        with self.assertRaises(state.StateError):
            state.update_item("o--r--1", colour="blue")
        self.assertFalse(state.path_for("o--r--1").exists())

    def test_log_appends_in_order(self):
        state.add_log("o--r--1", "spec approved")
        state.add_log("o--r--1", "build started")
        log = state.read_item("o--r--1")["log"]
        self.assertEqual([entry["text"] for entry in log], ["spec approved", "build started"])
        self.assertTrue(all(entry["at"] for entry in log))

    def test_update_keeps_the_log(self):
        state.add_log("o--r--1", "first")
        state.update_item("o--r--1", stage="Spec")
        self.assertEqual(len(state.read_item("o--r--1")["log"]), 1)

    def test_file_is_readable_markdown(self):
        state.update_item("o--r--1", stage="Build")
        state.add_log("o--r--1", "hello")
        text = state.path_for("o--r--1").read_text()
        self.assertTrue(text.startswith("# o--r--1"))
        self.assertIn("hello", text)

    def test_corrupt_file_is_an_error_not_an_empty_item(self):
        path = state.path_for("o--r--1")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# o--r--1\n\nthis is not a state file\n")
        with self.assertRaises(state.StateError):
            state.read_item("o--r--1")

    def test_list_items(self):
        state.update_item("o--r--1", stage="Build")
        state.update_item("o--r--2", stage="Spec")
        self.assertEqual(state.list_items(), ["o--r--1", "o--r--2"])


class SafeWriteTest(StateTestCase):
    """E6: a write that fails halfway leaves the old file intact."""

    def setUp(self):
        super().setUp()
        state.update_item("o--r--1", stage="Spec", branch="before")
        self.before = state.path_for("o--r--1").read_bytes()

    def assert_untouched(self):
        self.assertEqual(state.path_for("o--r--1").read_bytes(), self.before)
        self.assertEqual(self.leftovers(), [])

    def test_crash_while_writing_leaves_old_file(self):
        real_write = os.write

        def half_then_crash(fd, data):
            real_write(fd, data[: len(data) // 2])
            raise OSError("disk full")

        with mock.patch.object(state.os, "write", side_effect=half_then_crash), self.assertRaises(OSError):
            state.update_item("o--r--1", branch="after")
        self.assert_untouched()

    def test_crash_before_swap_leaves_old_file(self):
        with mock.patch.object(state.os, "replace", side_effect=OSError("power cut")), self.assertRaises(OSError):
            state.update_item("o--r--1", branch="after")
        self.assert_untouched()

    def test_crash_while_logging_leaves_old_file(self):
        with mock.patch.object(state.os, "fsync", side_effect=OSError("io error")), self.assertRaises(OSError):
            state.add_log("o--r--1", "never lands")
        self.assert_untouched()

    def test_control_a_normal_write_does_change_the_file(self):
        # Control: without a crash the same call does change the file, so the
        # tests above prove the crash was survived, not that nothing was written.
        state.update_item("o--r--1", branch="after")
        self.assertNotEqual(state.path_for("o--r--1").read_bytes(), self.before)
        self.assertEqual(state.read_item("o--r--1")["fields"]["branch"], "after")
        self.assertEqual(self.leftovers(), [])


class CliTest(StateTestCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = state.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_set_show_log(self):
        self.assertEqual(self.run_cli("set", "o--r--1", "stage=Build", "pr=7")[0], 0)
        self.assertEqual(self.run_cli("log", "o--r--1", "started")[0], 0)
        code, out, _ = self.run_cli("show", "o--r--1")
        self.assertEqual(code, 0)
        self.assertIn('"stage": "Build"', out)
        self.assertIn('"pr": 7', out)
        self.assertIn("started", out)

    def test_bad_field_exits_2(self):
        code, _, err = self.run_cli("set", "o--r--1", "colour=blue")
        self.assertEqual(code, 2)
        self.assertIn("colour", err)


if __name__ == "__main__":
    unittest.main()
