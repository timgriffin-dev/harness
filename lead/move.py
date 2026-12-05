#!/usr/bin/env python3
"""Move an item on the work board, but only when the evals allow it.

Stages, in order: Idea → Spec → Build → Review → Done.

The gate:
- **Review** needs a PR that closes the item, with green CI.
- **Done** needs that PR merged (a person merges) and green CI.
- Red CI, CI still running, or no CI at all: refused.
- Earlier stages need nothing, and moving back is always allowed.
- Work with no code (a settings change, say) has no PR. It may go straight to
  **Done** only if its issue carries the `no-code` label and a person closed it.

Facts are read fresh from GitHub right before every move, never from memory.
Every move and every refusal is logged in the item's file (see state.py). A
refusal lead can't resolve by waiting (anything but CI still running) is also
recorded as the item's `refusal`, a gate for Tim; a later move clears it.

Usage:
    move.py --owner OWNER --project NUMBER owner/repo#12 STAGE

Exit codes: 0 moved or already there, 1 refused, 2 error.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import facts  # noqa: E402
import gates  # noqa: E402
import state  # noqa: E402

STAGES = ["Idea", "Spec", "Build", "Review", "Done"]
STAGE_FIELD = "Status"
NO_CODE_LABEL = "no-code"
ITEM = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$")

Gh = Callable[[list[str]], Any]


class MoveError(Exception):
    """The move can't even be judged: unknown stage or item, or a board missing a stage."""


def gate(item: dict, to: str) -> list[str]:
    """Reasons the item may not move to `to`. Empty means allowed."""
    current = item.get("stage")
    if current in STAGES and STAGES.index(to) <= STAGES.index(current):
        return []  # moving back (or staying) is always allowed
    if to not in ("Review", "Done"):
        return []
    pr = item.get("pr")
    if pr is None:
        if to == "Done" and NO_CODE_LABEL in (item.get("labels") or []):
            if item.get("state") == "CLOSED":
                return []
            return [f"a {NO_CODE_LABEL} item reaches Done only after a person has closed its issue"]
        return [f"no PR closes this item, so there are no evals to trust for {to}"]
    reasons = []
    ci = pr.get("ci")
    if ci == "fail":
        reasons.append(f"CI is red on PR #{pr['number']}")
    elif ci == "none":
        reasons.append(f"no CI checks ran on PR #{pr['number']}; evals must run in CI")
    elif ci == "pending":
        reasons.append(f"CI is still running on PR #{pr['number']}; try again when it finishes")
    if pr.get("state") == "CLOSED":
        reasons.append(f"PR #{pr['number']} was closed without merging")
    if to == "Done" and pr.get("state") != "MERGED":
        reasons.append(f"PR #{pr['number']} isn't merged yet; a person merges before Done")
    return reasons


def option_id(owner: str, project: str, gh: Gh, to: str) -> tuple[str, str]:
    fields = gh(["project", "field-list", project, "--owner", owner, "--format", "json"]).get("fields") or []
    field = next((f for f in fields if f.get("name") == STAGE_FIELD), None)
    if field is None:
        raise MoveError(f"the board has no {STAGE_FIELD} field")
    option = next((o for o in field.get("options") or [] if o.get("name") == to), None)
    if option is None:
        raise MoveError(f"the board's {STAGE_FIELD} field has no {to!r} option")
    return field["id"], option["id"]


def move(owner: str, project: str, ref: str, to: str, gh: Gh = facts.run_gh) -> dict:
    if to not in STAGES:
        raise MoveError(f"unknown stage {to!r}; use one of {STAGES}")
    found = ITEM.match(ref)
    if not found:
        raise MoveError(f"item must look like owner/repo#12, got {ref!r}")
    repo, number = found.group(1), int(found.group(2))

    try:
        board = facts.gather(owner, project, gh)
    except facts.FactsError as exc:
        raise MoveError(str(exc)) from exc
    item = next((i for i in board["items"] if i["repo"] == repo and i["number"] == number), None)
    if item is None:
        raise MoveError(f"{ref} isn't on the board")

    key = state.item_id(repo, number)
    current = item["stage"]
    if current == to:
        return {"outcome": "unchanged", "from": current, "to": to, "reasons": []}

    reasons = gate(item, to)
    if reasons:
        state.add_log(key, f"refused {current} → {to}: {'; '.join(reasons)}")
        gates.record_refusal(key, "move", reasons)
        return {"outcome": "refused", "from": current, "to": to, "reasons": reasons}

    field_id, opt = option_id(owner, project, gh, to)
    project_id = gh(["project", "view", project, "--owner", owner, "--format", "json"])["id"]
    gh(["project", "item-edit", "--project-id", project_id, "--id", item["board_item_id"],
        "--field-id", field_id, "--single-select-option-id", opt, "--format", "json"])
    state.update_item(key, repo=repo, number=number, stage=to)
    state.add_log(key, f"moved {current} → {to}")
    gates.clear_refusal(key)
    return {"outcome": "moved", "from": current, "to": to, "reasons": []}


EXIT = {"moved": 0, "unchanged": 0, "refused": 1}


def main(argv: list[str] | None = None, gh: Gh = facts.run_gh) -> int:
    parser = argparse.ArgumentParser(description="Move a board item, gated by evals")
    parser.add_argument("--owner", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("item", help="owner/repo#12")
    parser.add_argument("stage", help=" | ".join(STAGES))
    args = parser.parse_args(argv)
    try:
        result = move(args.owner, args.project, args.item, args.stage, gh=gh)
    except (MoveError, facts.FactsError, state.StateError) as exc:
        print(f"move: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return EXIT[result["outcome"]]


if __name__ == "__main__":
    sys.exit(main())
