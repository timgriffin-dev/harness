#!/usr/bin/env python3
"""Spec 002, eval E7: a fix pushed to harness reaches repos that installed it.

Run from the harness root: python3 evals/plugin/update_check.py

In a sandbox (see sandbox.py): install harness@harness into a second repo,
then
- control: updating with no new commit leaves the installed version alone
  (so a changed version below is caused by the commit, not by any update),
- commit a fix to the marketplace copy, update, and check the installed
  version changed and the new installed copy has the fix.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sandbox import Sandbox, check, main  # noqa: E402

FIX = "UPDATE_PROBE.txt"


def body(box: Sandbox) -> None:
    box.make_marketplace()
    box.make_second_repo()
    box.install()
    first = box.installed()

    box.update()
    check(box.installed()["version"] == first["version"],
          "control: no new commit, no new version")

    box.commit_to_marketplace(FIX, "a fix\n")
    box.update()
    after = box.installed()
    check(after["version"] != first["version"], "a new commit gives a new installed version")
    check((Path(after["installPath"]) / FIX).is_file(), "the updated copy has the fix")


if __name__ == "__main__":
    sys.exit(main(body))
