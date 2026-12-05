"""Spec 002, eval E2: harness is a Claude Code plugin and its own marketplace.

Run: python3 -m unittest discover -s tests/plugin -p 'test_plugin_manifest.py'

Checks the two manifests the plugin system reads:
- `.claude-plugin/plugin.json`: the plugin, named `harness`, with no `version`
  field, so every commit is a new version and `claude plugin update` picks up
  any fix pushed to main.
- `.claude-plugin/marketplace.json`: a marketplace, also named `harness`, that
  lists this repo itself (source "./"), so other repos install it with
  `claude plugin marketplace add timgriffin-dev/harness` and
  `claude plugin install harness@harness`.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / ".claude-plugin" / "plugin.json"
MARKETPLACE = ROOT / ".claude-plugin" / "marketplace.json"

# Skills the plugin must ship (auto-discovered from skills/<name>/SKILL.md).
SKILLS = ["lead", "evals"]


def plugin_problems(plugin: dict) -> list[str]:
    problems = []
    if plugin.get("name") != "harness":
        problems.append("plugin.json: name must be 'harness'")
    if not isinstance(plugin.get("description"), str) or not plugin["description"].strip():
        problems.append("plugin.json: needs a description")
    if not isinstance(plugin.get("author"), dict) or not plugin["author"].get("name"):
        problems.append("plugin.json: needs author.name")
    if plugin.get("license") != "MIT":
        problems.append("plugin.json: license must be 'MIT' (matches LICENSE)")
    if "version" in plugin:
        problems.append("plugin.json: no 'version', so each commit is a new version")
    return problems


def marketplace_problems(market: dict) -> list[str]:
    problems = []
    if market.get("name") != "harness":
        problems.append("marketplace.json: name must be 'harness'")
    if not isinstance(market.get("owner"), dict) or not market["owner"].get("name"):
        problems.append("marketplace.json: needs owner.name")
    plugins = market.get("plugins")
    if not isinstance(plugins, list) or len(plugins) != 1:
        problems.append("marketplace.json: must list exactly one plugin")
        return problems
    entry = plugins[0]
    if entry.get("name") != "harness":
        problems.append("marketplace.json: the plugin entry must be named 'harness'")
    if entry.get("source") != "./":
        problems.append("marketplace.json: the plugin's source must be './' (this repo)")
    if "version" in entry:
        problems.append("marketplace.json: no 'version' on the entry either")
    return problems


GOOD_PLUGIN = {"name": "harness", "description": "d", "author": {"name": "a"}, "license": "MIT"}
GOOD_MARKET = {"name": "harness", "owner": {"name": "a"},
               "plugins": [{"name": "harness", "source": "./", "description": "d"}]}


class CheckerTest(unittest.TestCase):
    """Controls: the checkers accept a good manifest and can fail a bad one."""

    def test_good_manifests_pass(self):
        self.assertEqual(plugin_problems(GOOD_PLUGIN), [])
        self.assertEqual(marketplace_problems(GOOD_MARKET), [])

    def test_bad_manifests_fail(self):
        self.assertTrue(plugin_problems({**GOOD_PLUGIN, "version": "1.0.0"}))
        self.assertTrue(plugin_problems({**GOOD_PLUGIN, "name": "other"}))
        self.assertTrue(marketplace_problems({**GOOD_MARKET, "plugins": []}))
        bad_source = {**GOOD_MARKET, "plugins": [{"name": "harness", "source": "./sub"}]}
        self.assertTrue(marketplace_problems(bad_source))


class ManifestTest(unittest.TestCase):
    def load(self, path: Path) -> dict:
        self.assertTrue(path.is_file(), f"{path.relative_to(ROOT)} is missing")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            self.fail(f"{path.relative_to(ROOT)} is not valid JSON: {e}")
        self.assertIsInstance(data, dict)
        return data

    def test_plugin_manifest(self):
        self.assertEqual(plugin_problems(self.load(PLUGIN)), [])

    def test_marketplace_manifest(self):
        self.assertEqual(marketplace_problems(self.load(MARKETPLACE)), [])

    def test_ships_its_skills(self):
        for name in SKILLS:
            skill = ROOT / "skills" / name / "SKILL.md"
            self.assertTrue(skill.is_file(), f"skills/{name}/SKILL.md is missing")
            head = skill.read_text(encoding="utf-8").split("---")
            self.assertGreaterEqual(len(head), 3, f"skills/{name}/SKILL.md has no frontmatter")
            self.assertIn(f"name: {name}", head[1], f"skills/{name}: frontmatter name")


if __name__ == "__main__":
    unittest.main()
