"""Spec 002, eval E4: `/harness:evals` runs the current project's evals.

Run: python3 -m unittest discover -s tests/plugin -p 'test_plugin_evals_skill.py'

The plugin ships `skills/evals/SKILL.md`. Its one bash block runs the plugin's
own runner, `${CLAUDE_PLUGIN_ROOT}/evals/run_evals.py`, on the project Claude
is working in, passing `$ARGUMENTS` through (so `/harness:evals --only E3`
works). This test does what Claude Code does: substitutes both variables, with
the plugin copied to a cache-like folder far from any clone, and runs the
command from a second project.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "evals" / "plugin"))
from sandbox import copy_tracked  # noqa: E402
SKILL = ROOT / "skills" / "evals" / "SKILL.md"

BASH_BLOCK = re.compile(r"```(?:bash|sh)\n(.*?)```", re.S)

SECOND_REPO_EVALS = """
[[eval]]
id = "P1"
checks = "passes only inside the second repo (it has the marker file)"
run = "test -f marker.txt"
timeout = 30

[[eval]]
id = "F1"
checks = "always fails"
run = "exit 3"
timeout = 30
"""


def command_from(skill_text: str) -> str:
    blocks = BASH_BLOCK.findall(skill_text)
    if len(blocks) != 1:
        raise AssertionError(f"expected exactly one bash block in the skill, found {len(blocks)}")
    return blocks[0].strip()


class CopyTrackedTest(unittest.TestCase):
    """Control: the plugin copy holds what git tracks and nothing else."""

    def test_untracked_files_stay_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dest = Path(tmp) / "src", Path(tmp) / "dest"
            (src / "sub").mkdir(parents=True)
            (src / "sub" / "tracked.txt").write_text("t")
            (src / "untracked.txt").write_text("u")
            git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
            subprocess.run([*git, "init", "-q"], cwd=src, check=True)
            subprocess.run([*git, "add", "sub/tracked.txt"], cwd=src, check=True)
            copy_tracked(src, dest)
            self.assertTrue((dest / "sub" / "tracked.txt").is_file())
            self.assertFalse((dest / "untracked.txt").exists())


class EvalsSkillTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SKILL.is_file():
            raise AssertionError("skills/evals/SKILL.md is missing")
        cls.text = SKILL.read_text(encoding="utf-8")
        cls.tmp = Path(tempfile.mkdtemp(prefix="harness-e4-"))
        # The plugin as the cache holds it: a copy, under a version folder.
        cls.plugin = cls.tmp / "cache" / "harness" / "harness" / "0123abcd4567"
        copy_tracked(ROOT, cls.plugin)
        cls.repo = cls.tmp / "second-repo"
        (cls.repo / "evals").mkdir(parents=True)
        (cls.repo / "evals" / "evals.toml").write_text(SECOND_REPO_EVALS)
        (cls.repo / "marker.txt").write_text("this is the second repo\n")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_skill(self, arguments: str) -> subprocess.CompletedProcess:
        cmd = (command_from(self.text)
               .replace("${CLAUDE_PLUGIN_ROOT}", str(self.plugin))
               .replace("$ARGUMENTS", arguments))
        return subprocess.run(["bash", "-c", cmd], cwd=self.repo,
                              capture_output=True, text=True, timeout=120)

    def test_frontmatter_names_the_skill(self):
        self.assertTrue(self.text.startswith("---\n"))
        self.assertIn("name: evals", self.text.split("---")[1])

    def test_command_uses_the_plugin_runner_and_passes_arguments(self):
        cmd = command_from(self.text)
        self.assertIn("${CLAUDE_PLUGIN_ROOT}/evals/run_evals.py", cmd)
        self.assertIn("$ARGUMENTS", cmd)

    def test_runs_the_second_repos_passing_eval(self):
        r = self.run_skill("--only P1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("P1", r.stdout)

    def test_a_failing_eval_fails(self):
        # Control: the same command can fail, so a pass above means something.
        r = self.run_skill("--only F1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_no_arguments_runs_everything(self):
        r = self.run_skill("")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)  # F1 fails
        self.assertIn("P1", r.stdout)
        self.assertIn("F1", r.stdout)


if __name__ == "__main__":
    unittest.main()
