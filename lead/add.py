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
  GitHub spelled it.

Filing a follow-up (`--new`, spec 005): lead files a step report's
`followups` this way, and only this way.

- A blank title or why is an error (exit 2); nothing is filed.
- The repo must be in config, as above; otherwise it's refused before any write.
- An open issue whose title matches (trimmed, spaces collapsed, case ignored)
  is used instead of filing a second one ("created": false).
- Otherwise `gh issue create` files it, with the why in its body, and the new
  issue is added as above ("created": true).

Usage:
    add.py owner/repo#12
    add.py --new owner/repo --title "..." --why "..."

Prints {"outcome": "added" | "unchanged" | "refused", "stage": ..., "reasons": [...]},
and with --new also "issue": "owner/repo#N" (or null) and "created": true | false.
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
REPO = re.compile(r"^[\w.-]+/[\w.-]+$")
ISSUE_URL = re.compile(r"^https://github\.com/([\w.-]+/[\w.-]+)/issues/(\d+)$")
PULL_URL = re.compile(r"^https://github\.com/[\w.-]+/[\w.-]+/pull/\d+$")

Gh = Callable[[list[str]], Any]


def gh_cli(args: list[str]) -> Any:
    """The real `gh`: JSON for everything except `issue create`, which prints a URL."""
    if args[:2] == ["issue", "create"]:
        return facts.run_gh_text(args)
    return facts.run_gh(args)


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


def same_title(a: str, b: str) -> bool:
    return " ".join(a.split()).lower() == " ".join(b.split()).lower()


def check_repo(repo: str, config: dict) -> list[str]:
    """Reasons to refuse a repo that isn't in config (empty when it is)."""
    repos = config.get("repos")
    if not isinstance(repos, dict):
        raise AddError("config needs repos: {\"owner/name\": \"~/code/name\"}")
    if repo.lower() not in {str(r).lower() for r in repos}:
        return [f"{repo} isn't one of the repos in config ({', '.join(sorted(repos)) or 'none'})"]
    return []


def file_new(repo: str, title: str, why: str, gh: Gh = gh_cli) -> dict:
    """File a follow-up as an issue (unless an open one has the same title), then add it."""
    if not REPO.match(repo or ""):
        raise AddError(f"repo must look like owner/repo, got {repo!r}")
    if not (title or "").strip() or not (why or "").strip():
        raise AddError("a follow-up needs a non-blank --title and --why")
    title, why = " ".join(title.split()), why.strip()
    reasons = check_repo(repo, state.load_config())
    if reasons:
        return {**refused(reasons), "issue": None, "created": False}

    open_issues = gh(["issue", "list", "-R", repo, "--state", "open", "--json", "number,title,url",
                      "--limit", str(facts.ITEM_LIMIT)])
    if not isinstance(open_issues, list):
        raise AddError(f"the open issues of {repo} could not be read")
    match = next((i for i in open_issues if same_title(str(i.get("title") or ""), title)), None)
    if match is not None:
        number, created = int(match["number"]), False
    else:
        body = f"{why}\n\nFiled by lead from a step session's follow-ups."
        url = str(gh(["issue", "create", "-R", repo, "--title", title, "--body", body]) or "").strip()
        found = ISSUE_URL.match(url.splitlines()[-1] if url else "")
        if not found:
            raise AddError(f"gh issue create returned an unexpected URL {url!r}; check {repo} before filing again")
        repo, number, created = found.group(1), int(found.group(2)), True
    try:
        result = add(f"{repo}#{number}", gh=gh)
    except (AddError, facts.FactsError, state.StateError) as exc:
        if not created:
            raise
        raise AddError(f"filed {repo}#{number}, but couldn't add it to the board ({exc});"
                       f" don't file it again: run add.py {repo}#{number}") from exc
    return {**result, "issue": f"{repo}#{number}", "created": created}


def add(ref: str, gh: Gh = gh_cli) -> dict:
    found = ITEM.match(ref or "")
    if not found:
        raise AddError(f"item must look like owner/repo#12, got {ref!r}")
    repo, number = found.group(1), int(found.group(2))

    config = state.load_config()
    owner, project = str(config["owner"]), str(config["project"])
    reasons = check_repo(repo, config)
    if reasons:
        return refused(reasons)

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


def main(argv: list[str] | None = None, gh: Gh = gh_cli) -> int:
    parser = argparse.ArgumentParser(description="Put an open issue on the board in Idea")
    parser.add_argument("item", nargs="?", help="owner/repo#12")
    parser.add_argument("--new", metavar="OWNER/REPO", help="file a follow-up issue in this repo, then add it")
    parser.add_argument("--title", help="with --new: the issue's title")
    parser.add_argument("--why", help="with --new: one line on why, for the issue's body")
    args = parser.parse_args(argv)
    if (args.item is None) == (args.new is None):
        parser.error("give either owner/repo#12 or --new owner/repo --title ... --why ...")
    if args.new is None and (args.title is not None or args.why is not None):
        parser.error("--title and --why go with --new")
    try:
        if args.new is not None:
            result = file_new(args.new, args.title or "", args.why or "", gh=gh)
        else:
            result = add(args.item, gh=gh)
    except (AddError, facts.FactsError, state.StateError) as exc:
        print(f"add: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return EXIT[result["outcome"]]


if __name__ == "__main__":
    sys.exit(main())
