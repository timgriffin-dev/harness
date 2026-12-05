"""Spec 002, eval E3: nothing the plugin ships assumes where harness is cloned.

Run: python3 -m unittest discover -s tests/plugin -p 'test_plugin_paths.py'

An installed plugin lives in a versioned cache folder, not in ~/code/harness.
So every file Claude reads or runs from the plugin (skills, commands, agents,
hooks, the lead scripts and the eval runner):
- names no fixed clone path (`~/code/harness`, `$HOME/code/harness`,
  `/home/<user>/...`, `/Users/<user>/...`), and
- reaches its own files only through `${CLAUDE_PLUGIN_ROOT}/...`, and every
  such path exists in this repo.
The lead skill must actually use `${CLAUDE_PLUGIN_ROOT}/lead/`, so the
"every path exists" check is never vacuous.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# What the plugin ships for Claude to read or run. README, specs and tests are
# for people and CI, not loaded from the installed plugin.
SHIPPED_DIRS = ["skills", "commands", "agents", "hooks", "lead", "evals"]
TEXT_SUFFIXES = {".md", ".py", ".json", ".toml", ".sh", ""}

FIXED_PATH = re.compile(r"(?:~|\$HOME|\$\{HOME\})/code/harness|/(?:home|Users)/[A-Za-z0-9_.-]+/")
ROOT_REF = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/([A-Za-z0-9_./-]+)")


def shipped_files() -> list[Path]:
    files = []
    for d in SHIPPED_DIRS:
        base = ROOT / d
        if base.is_dir():
            files += [p for p in base.rglob("*")
                      if p.is_file() and p.suffix in TEXT_SUFFIXES and "__pycache__" not in p.parts]
    return sorted(files)


def fixed_paths(text: str) -> list[str]:
    return FIXED_PATH.findall(text)


def root_refs(text: str) -> list[str]:
    return [m.rstrip(".") for m in ROOT_REF.findall(text)]


def missing_refs(refs: list[str], root: Path) -> list[str]:
    return [r for r in refs if not (root / r).exists()]


class CheckerTest(unittest.TestCase):
    """Controls: each check finds what it looks for, so 'nothing found' means something."""

    def test_finds_a_fixed_path(self):
        self.assertTrue(fixed_paths("Scripts live in `~/code/harness/lead/`."))
        self.assertTrue(fixed_paths("python3 /home/someone/code/x.py"))
        self.assertTrue(fixed_paths('python3 "$HOME/code/harness/lead/brief.py"'))
        self.assertTrue(fixed_paths("cd ${HOME}/code/harness"))
        self.assertTrue(fixed_paths("open /Users/someone/code/harness"))
        self.assertFalse(fixed_paths('python3 "${CLAUDE_PLUGIN_ROOT}/lead/brief.py"'))

    def test_finds_plugin_root_refs_and_flags_missing_ones(self):
        refs = root_refs('run `python3 "${CLAUDE_PLUGIN_ROOT}/evals/run_evals.py"` and '
                         '`${CLAUDE_PLUGIN_ROOT}/lead/no_such_script.py`.')
        self.assertEqual(refs, ["evals/run_evals.py", "lead/no_such_script.py"])
        self.assertEqual(missing_refs(refs, ROOT), ["lead/no_such_script.py"])

    def test_scan_sees_shipped_files(self):
        names = {p.relative_to(ROOT).as_posix() for p in shipped_files()}
        self.assertIn("evals/run_evals.py", names)
        self.assertIn("skills/lead/SKILL.md", names)


class ShippedFilesTest(unittest.TestCase):
    def test_no_fixed_clone_paths(self):
        found = {}
        for p in shipped_files():
            hits = fixed_paths(p.read_text(encoding="utf-8", errors="replace"))
            if hits:
                found[p.relative_to(ROOT).as_posix()] = sorted(set(hits))
        self.assertEqual(found, {}, "shipped files name a fixed clone path")

    def test_every_plugin_root_path_exists(self):
        broken = {}
        for p in shipped_files():
            bad = missing_refs(root_refs(p.read_text(encoding="utf-8", errors="replace")), ROOT)
            if bad:
                broken[p.relative_to(ROOT).as_posix()] = bad
        self.assertEqual(broken, {}, "${CLAUDE_PLUGIN_ROOT} paths that don't exist")

    def test_lead_skill_runs_scripts_from_the_plugin(self):
        text = (ROOT / "skills" / "lead" / "SKILL.md").read_text(encoding="utf-8")
        lead_refs = [r for r in root_refs(text) if r.startswith("lead/")]
        self.assertTrue(lead_refs, "the lead skill should run its scripts as ${CLAUDE_PLUGIN_ROOT}/lead/...")


if __name__ == "__main__":
    unittest.main()
