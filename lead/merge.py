#!/usr/bin/env python3
"""Merge an item's PR, but only when you said so and the evals allow it.

lead runs this only after you tell it "merge #N" in chat. It never merges on
its own. The script then refuses unless the PR:

- is open and not a draft,
- closes the item,
- has no conflicts (GitHub says MERGEABLE),
- has green CI. Red, still running or no CI at all is refused.

It merges exactly the commit CI checked (GitHub refuses if anything was pushed
since), then moves the item to Done through move.py's gate. Every merge and
every refusal is logged in the item's file. A refusal that isn't transient
(CI still running, GitHub still checking mergeability) is also recorded as
the item's `refusal`, a gate for Tim; a later merge clears it.

Usage:
    merge.py --owner OWNER --project NUMBER owner/repo#12

Exit codes: 0 merged, 1 refused, 2 error.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import facts  # noqa: E402
import gates  # noqa: E402
import move  # noqa: E402
import state  # noqa: E402

PR_JSON = "number,state,isDraft,mergeable,headRefOid,closingIssuesReferences,statusCheckRollup"

Gh = Callable[[list[str]], Any]


class MergeError(Exception):
    """The merge can't be judged or GitHub refused it."""


def gate(pr: dict, number: int) -> list[str]:
    """Reasons this PR may not be merged. Empty means allowed."""
    n = pr["number"]
    reasons = []
    if pr.get("state") == "MERGED":
        reasons.append(f"PR #{n} is already merged")
    elif pr.get("state") != "OPEN":
        reasons.append(f"PR #{n} is closed")
    if pr.get("isDraft"):
        reasons.append(f"PR #{n} is a draft")
    mergeable = pr.get("mergeable")
    if mergeable == "CONFLICTING":
        reasons.append(f"PR #{n} has a conflict with its base branch")
    elif mergeable != "MERGEABLE":
        reasons.append(f"GitHub is still checking whether PR #{n} can merge; try again shortly")
    ci = facts.ci_result(pr.get("statusCheckRollup"))
    if ci == "fail":
        reasons.append(f"CI is red on PR #{n}")
    elif ci == "pending":
        reasons.append(f"CI is still running on PR #{n}")
    elif ci == "none":
        reasons.append(f"no CI checks ran on PR #{n}; evals must run in CI")
    closes = {ref.get("number") for ref in pr.get("closingIssuesReferences") or []}
    if number not in closes:
        reasons.append(f"PR #{n} doesn't close this item")
    return reasons


def merge(owner: str, project: str, ref: str, gh: Gh = facts.run_gh) -> dict:
    found = move.ITEM.match(ref)
    if not found:
        raise MergeError(f"item must look like owner/repo#12, got {ref!r}")
    repo, number = found.group(1), int(found.group(2))
    key = state.item_id(repo, number)

    try:
        board = facts.gather(owner, project, gh)
    except facts.FactsError as exc:
        raise MergeError(str(exc)) from exc
    item = next((i for i in board["items"] if i["repo"] == repo and i["number"] == number), None)
    if item is None:
        raise MergeError(f"{ref} isn't on the board")

    if item["pr"] is None:
        reasons = ["no PR closes this item"]
    else:
        # Re-read the PR itself: the board summary doesn't carry mergeability or the head commit.
        pr = gh(["pr", "view", str(item["pr"]["number"]), "-R", repo, "--json", PR_JSON])
        reasons = gate(pr, number)
    if reasons:
        state.add_log(key, f"merge refused: {'; '.join(reasons)}")
        gates.record_refusal(key, "merge", reasons)
        return {"outcome": "refused", "reasons": reasons}

    result = gh(["api", "-X", "PUT", f"repos/{repo}/pulls/{pr['number']}/merge",
                 "-f", "merge_method=merge", "-f", f"sha={pr['headRefOid']}"])
    if not result.get("merged"):
        state.add_log(key, f"GitHub refused to merge PR #{pr['number']}: {result.get('message')}")
        raise MergeError(f"GitHub refused to merge PR #{pr['number']}: {result.get('message')}")
    state.add_log(key, f"merged PR #{pr['number']} at {pr['headRefOid'][:7]}")
    gates.clear_refusal(key)

    moved = move.move(owner, project, ref, "Done", gh=gh)
    return {"outcome": "merged", "reasons": [], "pr": pr["number"], "board": moved}


EXIT = {"merged": 0, "refused": 1}


def main(argv: list[str] | None = None, gh: Gh = facts.run_gh) -> int:
    parser = argparse.ArgumentParser(description="Merge an item's PR, gated by evals")
    parser.add_argument("--owner", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("item", help="owner/repo#12")
    args = parser.parse_args(argv)
    try:
        result = merge(args.owner, args.project, args.item, gh=gh)
    except (MergeError, move.MoveError, facts.FactsError, state.StateError) as exc:
        print(f"merge: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return EXIT[result["outcome"]]


if __name__ == "__main__":
    sys.exit(main())
