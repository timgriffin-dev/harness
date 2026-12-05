#!/usr/bin/env python3
"""Read the work board, its issues, PRs and CI through `gh`, and print one JSON summary.

lead uses this before it says anything about the state of the work, so what it
reports comes from GitHub, not from memory.

Usage:
    facts.py --owner OWNER --project NUMBER

Output (stdout), one entry per board item, in board order:

    {"project": "...", "fetched_at": "...", "counts": {"Build": 1, ...},
     "items": [{"kind": "issue" | "draft", "repo": "owner/name" | null,
                "number": 12 | null, "title": "...", "url": "..." | null,
                "stage": "Build" | null, "labels": [...], "state": "OPEN" | "CLOSED" | null,
                "pr": null | {"number", "url", "state", "draft", "branch", "head",
                              "ci": "pass" | "fail" | "pending" | "none"}}]}

Exit codes: 0 on success; 2 when the board is empty, unreadable or only partly
read, or `gh` fails. An empty board is never reported as "nothing to do".

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Callable

PR_FIELDS = "number,title,url,state,isDraft,headRefName,headRefOid,closingIssuesReferences,statusCheckRollup"
ITEM_LIMIT = 500
PR_LIMIT = 200

# Check results that count as green. Anything not listed here, including a value
# GitHub adds in future, is treated as a failure: fail closed.
PASSING = {"SUCCESS", "NEUTRAL", "SKIPPED"}
PENDING_STATES = {"PENDING", "EXPECTED", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED"}


class FactsError(Exception):
    """The facts can't be trusted: an empty or partial board, or a failed gh call."""


Gh = Callable[[list[str]], Any]


def run_gh(args: list[str]) -> Any:
    """Run `gh` and parse its JSON output."""
    try:
        done = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=60)
    except FileNotFoundError as exc:
        raise FactsError("gh is not installed") from exc
    except subprocess.TimeoutExpired as exc:
        raise FactsError(f"gh {' '.join(args[:2])} timed out") from exc
    if done.returncode != 0:
        raise FactsError(f"gh {' '.join(args[:2])} failed: {done.stderr.strip()}")
    try:
        return json.loads(done.stdout)
    except json.JSONDecodeError as exc:
        raise FactsError(f"gh {' '.join(args[:2])} returned something that isn't JSON") from exc


def run_gh_text(args: list[str]) -> str:
    """Run `gh` for a command that prints text, not JSON (like `gh issue create`)."""
    try:
        done = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=60)
    except FileNotFoundError as exc:
        raise FactsError("gh is not installed") from exc
    except subprocess.TimeoutExpired as exc:
        raise FactsError(f"gh {' '.join(args[:2])} timed out") from exc
    if done.returncode != 0:
        raise FactsError(f"gh {' '.join(args[:2])} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def ci_result(checks: list[dict] | None) -> str:
    """Collapse a PR's checks into pass, fail, pending or none."""
    if not checks:
        return "none"
    pending = False
    for check in checks:
        if check.get("__typename") == "StatusContext":
            state = (check.get("state") or "").upper()
            if state in PENDING_STATES:
                pending = True
            elif state not in PASSING:
                return "fail"
        else:
            status = (check.get("status") or "").upper()
            if status != "COMPLETED":
                pending = True
                continue
            if (check.get("conclusion") or "").upper() not in PASSING:
                return "fail"
    return "pending" if pending else "pass"


def pick_pr(prs: list[dict], number: int) -> dict | None:
    """The PR that closes this issue: an open one if any, else the newest."""
    linked = [p for p in prs if any(ref.get("number") == number for ref in p.get("closingIssuesReferences") or [])]
    if not linked:
        return None
    open_prs = [p for p in linked if p.get("state") == "OPEN"]
    chosen = max(open_prs or linked, key=lambda p: p["number"])
    return {
        "number": chosen["number"],
        "url": chosen.get("url"),
        "state": chosen.get("state"),
        "draft": bool(chosen.get("isDraft")),
        "branch": chosen.get("headRefName"),
        "head": chosen.get("headRefOid"),
        "ci": ci_result(chosen.get("statusCheckRollup")),
    }


def check_board(board: Any) -> list[dict]:
    if not isinstance(board, dict) or not isinstance(board.get("items"), list):
        raise FactsError("the board could not be read")
    items = board["items"]
    if not items:
        raise FactsError("the board is empty; refusing to report 'nothing to do'")
    total = board.get("totalCount")
    if isinstance(total, int) and total > len(items):
        raise FactsError(f"only {len(items)} of {total} board items were read")
    return items


def summarize(board: Any, prs_by_repo: dict[str, list[dict]], issue_states_by_repo: dict[str, dict[int, str]]) -> dict:
    items = check_board(board)
    out = []
    for item in items:
        content = item.get("content") or {}
        stage = item.get("status") or None
        if content.get("type") == "Issue":
            repo, number = content.get("repository"), content.get("number")
            out.append({
                "board_item_id": item.get("id"),
                "kind": "issue",
                "repo": repo,
                "number": number,
                "title": content.get("title") or item.get("title"),
                "url": content.get("url"),
                "stage": stage,
                "labels": list(item.get("labels") or []),
                "state": issue_states_by_repo.get(repo, {}).get(number),
                "pr": pick_pr(prs_by_repo.get(repo, []), number),
            })
        else:
            out.append({
                "board_item_id": item.get("id"),
                "kind": "draft",
                "repo": None,
                "number": None,
                "title": content.get("title") or item.get("title"),
                "url": None,
                "stage": stage,
                "labels": list(item.get("labels") or []),
                "state": None,
                "pr": None,
            })
    counts = Counter(i["stage"] or "No stage" for i in out)
    return {"counts": dict(counts), "items": out}


def gather(owner: str, project: str, gh: Gh) -> dict:
    board = gh(["project", "item-list", project, "--owner", owner, "--format", "json", "--limit", str(ITEM_LIMIT)])
    items = check_board(board)
    repos = sorted({(i.get("content") or {}).get("repository") for i in items} - {None})
    prs_by_repo, states_by_repo = {}, {}
    for repo in repos:
        prs_by_repo[repo] = gh(["pr", "list", "-R", repo, "--state", "all", "--limit", str(PR_LIMIT), "--json", PR_FIELDS])
        issues = gh(["issue", "list", "-R", repo, "--state", "all", "--limit", str(ITEM_LIMIT), "--json", "number,state"])
        states_by_repo[repo] = {i["number"]: i["state"] for i in issues}
    summary = summarize(board, prs_by_repo, states_by_repo)
    return {
        "project": f"{owner}/{project}",
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **summary,
    }


def main(argv: list[str] | None = None, gh: Gh = run_gh) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--owner", required=True, help="board owner (user or org)")
    parser.add_argument("--project", required=True, help="board number")
    args = parser.parse_args(argv)
    try:
        result = gather(args.owner, args.project, gh)
    except FactsError as exc:
        print(f"facts: {exc}", file=sys.stderr)
        return 2
    json.dump(result, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
