#!/usr/bin/env python3
"""Spec 002, eval E6: a second repo installs harness and runs its evals through it.

Run from the harness root: python3 evals/plugin/install_check.py

In a sandbox (see sandbox.py): add this checkout as a marketplace, install
harness@harness into a second repo at project scope, then check that
- the plugin is enabled for that repo and recorded in its .claude/settings.json,
  along with the harness marketplace, so a fresh clone is offered it,
- the installed copy (in the plugin cache, not this checkout) has the skills,
  the lead scripts and the eval runner,
- the installed runner runs the second repo's evals: its passing eval passes,
  and (control) its failing eval fails.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sandbox import PLUGIN_ID, Sandbox, check, main  # noqa: E402

SHIPPED = ["skills/lead/SKILL.md", "skills/evals/SKILL.md", "evals/run_evals.py",
           "lead/brief.py", "lead/report.py", "lead/move.py", "lead/merge.py"]


def body(box: Sandbox) -> None:
    box.make_marketplace()
    box.make_second_repo()
    box.install()

    entry = box.installed()
    check(entry.get("enabled") is True, "the plugin is enabled")
    settings = box.repo / ".claude" / "settings.json"
    project = json.loads(settings.read_text()) if settings.exists() else {}
    check(project.get("enabledPlugins", {}).get(PLUGIN_ID) is True,
          "the second repo's .claude/settings.json enables it")
    # Without the marketplace in the committed file, a fresh clone has nothing
    # to install harness from, so it is never offered.
    check("harness" in project.get("extraKnownMarketplaces", {}),
          "the second repo's .claude/settings.json declares the harness marketplace")

    installed = Path(entry["installPath"])
    check(box.config in installed.parents, "the installed copy lives in the plugin cache")
    for rel in SHIPPED:
        check((installed / rel).is_file(), f"the installed copy has {rel}")

    runner = installed / "evals" / "run_evals.py"
    ok = subprocess.run([sys.executable, str(runner), "--only", "P1"], cwd=box.repo,
                        capture_output=True, text=True, timeout=120)
    check(ok.returncode == 0, "the installed runner passes the second repo's passing eval")
    bad = subprocess.run([sys.executable, str(runner), "--only", "F1"], cwd=box.repo,
                         capture_output=True, text=True, timeout=120)
    check(bad.returncode == 1, "control: the installed runner fails its failing eval")


if __name__ == "__main__":
    sys.exit(main(body))
