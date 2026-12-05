"""Tests for lead/project.py. Run: python3 -m unittest tests/test_lead_project.py

Spec 004, eval E6: lead's per-repo files are written only for configured repos,
only with the required sections and no secrets, and every write is logged.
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

try:
    import project  # noqa: E402
except ImportError:  # not built yet: every test fails with a clear message
    project = None

GOOD = """# o/r

## Goal
- a small site that shows the work

## Priority
- o/r#4, then o/r#6

## Standing rules
- no new dependencies without asking

## Warnings
- none
"""

FAKE_KEY = "AK" + "IA" + "ABCDEFGHIJKLMNOP"


def log_lines(home):
    path = home / "log.md"
    if not path.exists():
        return []
    return [line.split(" ", 2)[2] for line in path.read_text().splitlines() if line.startswith("- ")]


class ProjectTestCase(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(project, "lead/project.py doesn't exist yet")
        self.home = Path(tempfile.mkdtemp(prefix="harness-home-"))
        patcher = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.write_config({"owner": "me", "project": "1", "repos": {"o/r": "~/code/r"}})
        self.drafts = Path(tempfile.mkdtemp(prefix="harness-drafts-"))

    def write_config(self, config):
        (self.home / "config.json").write_text(json.dumps(config))

    def draft(self, text):
        path = self.drafts / "project.md"
        path.write_text(text)
        return str(path)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = project.main(list(argv))
        self.out, self.err = out.getvalue(), err.getvalue()
        return code

    def result(self):
        return json.loads(self.out)

    def files(self):
        folder = self.home / "projects"
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


class WriteShowTest(ProjectTestCase):
    def test_write_then_show(self):
        self.assertEqual(self.run_cli("write", "o/r", self.draft(GOOD)), 0)
        self.assertEqual((self.home / "projects" / "o--r.md").read_text(), GOOD)
        self.assertEqual(log_lines(self.home), ["project o--r updated"])
        self.assertEqual(self.run_cli("show", "o/r"), 0)
        self.assertEqual(self.result()["text"], GOOD)
        self.assertEqual(self.result()["repo"], "o/r")

    def test_missing_file_shows_null(self):
        self.assertEqual(self.run_cli("show", "o/r"), 0)
        self.assertIsNone(self.result()["text"])

    def test_repo_matches_config_case_insensitively_and_uses_its_spelling(self):
        self.write_config({"owner": "me", "project": "1", "repos": {"O/R": "~/code/r"}})
        self.assertEqual(self.run_cli("write", "o/r", self.draft(GOOD)), 0)
        self.assertEqual(self.files(), ["O--R.md"])


class RefuseTest(ProjectTestCase):
    def assert_refused(self, *argv):
        self.assertEqual(self.run_cli(*argv), 1)
        self.assertEqual(self.result()["outcome"], "refused")
        self.assertEqual(self.files(), [])
        self.assertEqual(log_lines(self.home), [])

    def test_unconfigured_repo(self):
        self.assert_refused("write", "x/y", self.draft(GOOD))

    def test_missing_section(self):
        self.assert_refused("write", "o/r", self.draft(GOOD.replace("## Standing rules\n", "")))

    def test_secret(self):
        self.assert_refused("write", "o/r", self.draft(GOOD.replace("- none", f"- key {FAKE_KEY}")))
        self.assertNotIn(FAKE_KEY, self.out + self.err)

    def test_control_the_good_text_is_written(self):
        self.assertEqual(self.run_cli("write", "o/r", self.draft(GOOD)), 0)


class ErrorTest(ProjectTestCase):
    def test_no_config_exits_2(self):
        (self.home / "config.json").unlink()
        self.assertEqual(self.run_cli("write", "o/r", self.draft(GOOD)), 2)
        self.assertEqual(self.files(), [])

    def test_bad_reference_exits_2(self):
        for bad in ("o/r/../x", "nope", "../o/r"):
            with self.subTest(ref=bad):
                self.assertEqual(self.run_cli("write", bad, self.draft(GOOD)), 2)
        self.assertEqual(self.files(), [])


if __name__ == "__main__":
    unittest.main()
