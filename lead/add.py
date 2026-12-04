#!/usr/bin/env python3
"""Put an existing, open issue on the work board, in Idea.

This is the only way lead adds an issue to the board.

- Owner and board number come from `$HARNESS_HOME/config.json` (default
  `~/.harness/`), the same file `brief.py` reads.
- The issue's repo must be a key of the config's `repos` (compared
  case-insensitively). Any other repo is refused, and so are a closed issue,
  a pull request, and an issue that now lives in another repo (transferred).
- Already on the board: no change, whatever its stage. Adding never moves work
  back. The one exception is an item on the board with no stage (an earlier add
  that stopped halfway): it gets Idea, without a second add.
- Everything is checked before anything is written, in this order: config,
  repo, issue, board, Idea option. A refusal or an error never touches the
  board, and a refusal never creates an item file.
- An add is recorded in the item's file (see state.py) under the repo name as
  GitHub spells it.

Usage:
    add.py owner/repo#12

Prints {"outcome": "added" | "unchanged" | "refused", "stage": ..., "reasons": [...]}.
Exit codes: 0 added or already there, 1 refused, 2 error.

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
import move  # noqa: E402
import state  # noqa: E402

STAGE = "Idea"
ITEM = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$")
ISSUE_URL = re.compile(r"^https://github\.com/([\w.-]+/[\w.-]+)/issues/(\d+)$")
PULL_URL = re.compile(r"^https://github\.com/[\w.-]+/[\w.-]+/pull/\d+$")

Gh = Callable[[list[str]], Any]


class AddError(Exception):
    """The add can't be judged or done: bad reference, config, issue or board."""


def refused(reasons: list[str]) -> dict:
    return {"outcome": "refused", "stage": None, "reasons": reasons}


def read_board(owner: str, project: str, gh: Gh) -> list[dict]:
    """Every item on the board. Empty is fine here; partly read is not."""
    board = gh(["project", "item-list", project, "--owner", owner, "--format", "json",
                "--limit", str(facts.ITEM_LIMIT)])
    if not isinstance(board, dict) or not isinstance(board.get("items"), list):
        raise AddError("the board could not be read")
    items = board["items"]
    total = board.get("totalCount")
    if isinstance(total, int) and total > len(items):
        raise AddError(f"only {len(items)} of {total} board items were read")
    return items


def find_on_board(items: list[dict], repo: str, number: int) -> dict | None:
    for item in items:
        content = item.get("content") or {}
        if (content.get("type") == "Issue" and content.get("number") == number
                and str(content.get("repository") or "").lower() == repo.lower()):
            return item
    return None


def add(ref: str, gh: Gh = facts.run_gh) -> dict:
    found = ITEM.match(ref or "")
    if not found:
        raise AddError(f"item must look like owner/repo#12, got {ref!r}")
    repo, number = found.group(1), int(found.group(2))

    config = state.load_config()
    owner, project = str(config["owner"]), str(config["project"])
    repos = config.get("repos")
    if not isinstance(repos, dict):
        raise AddError("config needs repos: {\"owner/name\": \"~/code/name\"}")
    if repo.lower() not in {str(r).lower() for r in repos}:
        return refused([f"{repo} isn't one of the repos in config ({', '.join(sorted(repos)) or 'none'})"])

    issue = gh(["issue", "view", str(number), "-R", repo, "--json", "number,title,state,url"])
    if not isinstance(issue, dict) or issue.get("number") != number:
        raise AddError(f"{ref} could not be read as an issue")
    if issue.get("state") != "OPEN":
        return refused([f"{ref} is closed; there is nothing left to do on it"])
    url = str(issue.get("url") or "")
    if PULL_URL.match(url):
        return refused([f"{ref} is a pull request, not an issue; only issues go on the board"])
    spelled = ISSUE_URL.match(url)
    if not spelled or spelled.group(2) != str(number):
        raise AddError(f"{ref}: gh returned an unexpected issue URL {url!r}")
    if spelled.group(1).lower() != repo.lower():
        return refused([f"{ref} now lives in {spelled.group(1)} (transferred?); add it under that name"])
    repo = spelled.group(1)  # GitHub's spelling, for the board match and item file

    on_board = find_on_board(read_board(owner, project, gh), repo, number)
    if on_board is not None and on_board.get("status"):
        return {"outcome": "unchanged", "stage": on_board["status"], "reasons": []}

    try:
        field_id, option = move.option_id(owner, project, gh, STAGE)
    except move.MoveError as exc:
        raise AddError(str(exc)) from exc
    project_id = gh(["project", "view", project, "--owner", owner, "--format", "json"])["id"]

    if on_board is None:
        added = gh(["project", "item-add", project, "--owner", owner, "--url", url, "--format", "json"])
        item_id = added.get("id") if isinstance(added, dict) else None
        if not item_id:
            raise AddError("gh project item-add returned no item id; run add.py again to repair it")
        note = f"added to the board in {STAGE}"
    else:
        item_id = on_board["id"]
        note = f"added: set {STAGE} on a board item that had no stage"
    gh(["project", "item-edit", "--project-id", project_id, "--id", item_id,
        "--field-id", field_id, "--single-select-option-id", option, "--format", "json"])

    key = state.item_id(repo, number)
    state.update_item(key, repo=repo, number=number, title=issue.get("title"), stage=STAGE)
    state.add_log(key, note)
    return {"outcome": "added", "stage": STAGE, "reasons": []}


EXIT = {"added": 0, "unchanged": 0, "refused": 1}


def main(argv: list[str] | None = None, gh: Gh = facts.run_gh) -> int:
    parser = argparse.ArgumentParser(description="Put an open issue on the board in Idea")
    parser.add_argument("item", help="owner/repo#12")
    args = parser.parse_args(argv)
    try:
        result = add(args.item, gh=gh)
    except (AddError, facts.FactsError, state.StateError) as exc:
        print(f"add: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return EXIT[result["outcome"]]


if __name__ == "__main__":
    sys.exit(main())
