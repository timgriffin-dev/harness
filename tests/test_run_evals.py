"""Tests for evals/run_evals.py. Run: python3 -m unittest discover -s tests"""

import contextlib
import io
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))
import run_evals  # noqa: E402


def make_project(toml: str, files: dict[str, str] | None = None, git: bool = False) -> Path:
    root = Path(tempfile.mkdtemp(prefix="harness-test-"))
    (root / "evals").mkdir()
    (root / "evals" / "evals.toml").write_text(textwrap.dedent(toml))
    for name, body in (files or {}).items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
    if git:
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def run(*argv: str) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = run_evals.main(list(argv))
    return code, out.getvalue() + err.getvalue()


PASS_AND_FAIL = """
    [[eval]]
    id = "must-pass"
    checks = "a command that succeeds"
    run = "true"

    [[eval]]
    id = "must-fail"
    checks = "a command that fails"
    run = "echo boom; exit 3"
"""


class RunnerTests(unittest.TestCase):
    def test_passing_case_passes(self):
        root = make_project(PASS_AND_FAIL)
        code, out = run(str(root), "--only", "must-pass")
        self.assertEqual(code, 0, out)
        self.assertIn("PASS    must-pass", out)

    def test_failing_case_fails_and_shows_output(self):
        root = make_project(PASS_AND_FAIL)
        code, out = run(str(root), "--only", "must-fail")
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL    must-fail", out)
        self.assertIn("boom", out)

    def test_one_failure_fails_the_run(self):
        code, out = run(str(make_project(PASS_AND_FAIL)))
        self.assertEqual(code, 1, out)
        self.assertIn("1 of 2 passed", out)

    def test_no_evals_is_a_failure(self):
        code, out = run(str(make_project("# nothing here\n")))
        self.assertEqual(code, 1)
        self.assertIn("no evals found", out)

    def test_missing_eval_file_is_a_failure(self):
        root = Path(tempfile.mkdtemp())
        code, out = run(str(root))
        self.assertEqual(code, 1)
        self.assertIn("no eval file", out)

    def test_timeout_fails_and_kills_the_command(self):
        root = make_project("""
            [[eval]]
            id = "slow"
            run = "sleep 30"
            timeout = 0.5
        """)
        code, out = run(str(root))
        self.assertEqual(code, 1)
        self.assertIn("TIMEOUT", out)

    def test_timeout_kills_child_processes(self):
        marker = Path(tempfile.mkdtemp()) / "child-survived"
        root = make_project(f"""
            [[eval]]
            id = "slow-child"
            run = "(sleep 1.5; touch {marker}) & wait"
            timeout = 0.5
        """)
        code, out = run(str(root))
        self.assertEqual(code, 1)
        time.sleep(2)
        self.assertFalse(marker.exists(), "child process outlived the timeout")

    def test_timeout_does_not_hang_on_background_children(self):
        # A child that outlives the shell must not keep the runner waiting.
        root = make_project("""
            [[eval]]
            id = "leaves-child"
            run = "sleep 30 & exit 0"
            timeout = 5
        """)
        code, out = run(str(root))
        self.assertEqual(code, 0, out)

    def test_runs_in_a_throwaway_copy(self):
        root = make_project("""
            [[eval]]
            id = "writes"
            run = "test -f data.txt && test \\"$PWD\\" != \\"$HARNESS_PROJECT_DIR\\" && echo changed > data.txt && touch new.txt"
        """, files={"data.txt": "original"})
        code, out = run(str(root))
        self.assertEqual(code, 0, out)
        self.assertEqual((root / "data.txt").read_text(), "original")
        self.assertFalse((root / "new.txt").exists())

    def test_git_project_copy_skips_ignored_files(self):
        root = make_project("""
            [[eval]]
            id = "clean-copy"
            run = "test -f src.txt && test ! -e build/out.bin"
        """, files={".gitignore": "build/\n", "src.txt": "x", "build/out.bin": "stale"}, git=True)
        code, out = run(str(root))
        self.assertEqual(code, 0, out)

    def test_baseline_passes_when_every_eval_fails(self):
        code, out = run(str(make_project(PASS_AND_FAIL)), "--baseline", "--only", "must-fail")
        self.assertEqual(code, 0, out)

    def test_baseline_flags_evals_that_already_pass(self):
        code, out = run(str(make_project(PASS_AND_FAIL)), "--baseline")
        self.assertEqual(code, 1)
        self.assertIn("must-pass already pass", out)

    def test_rejects_bad_eval_files(self):
        bad = {
            "missing run": '[[eval]]\nid = "a"\n',
            "duplicate id": '[[eval]]\nid = "a"\nrun = "true"\n[[eval]]\nid = "a"\nrun = "true"\n',
            "unknown key": '[[eval]]\nid = "a"\nrun = "true"\nexpect = "x"\n',
            "bad timeout": '[[eval]]\nid = "a"\nrun = "true"\ntimeout = 0\n',
            "bad toml": "[[eval\n",
        }
        for name, toml in bad.items():
            with self.subTest(name):
                code, out = run(str(make_project(toml)))
                self.assertEqual(code, 1, out)
                self.assertIn("error:", out)

    def test_unknown_only_id_is_an_error(self):
        code, out = run(str(make_project(PASS_AND_FAIL)), "--only", "nope")
        self.assertEqual(code, 1)
        self.assertIn("unknown eval ids", out)


if __name__ == "__main__":
    unittest.main()
