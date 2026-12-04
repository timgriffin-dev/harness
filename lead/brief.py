#!/usr/bin/env python3
"""The facts behind lead's `brief`: what changed since the last brief, and what needs attention.

Reads the board fresh from GitHub (facts.py), compares it with the snapshot
saved at the last brief, and prints:

    {"since": "<time of last saved brief>" | null,
     "changes": ["o/r#12 moved Spec → Build", ...],
     "attention": ["o/r#12: PR #7 is green and in Review; merge on your word", ...],
     "facts": {...the full facts.py output...}}

The model writes the brief itself from this: the decisions Tim needs to make,
with a recommendation each, and what lead plans to start. This script only
supplies facts, so the brief never relies on memory.

Settings come from `$HARNESS_HOME/config.json` (default `~/.harness/`):
    {"owner": "github-user", "project": "2"}

Usage:
    brief.py           look, without changing the saved snapshot
    brief.py --save    look, then save this as the new snapshot (do this when Tim has seen it)

Exit codes: 0 on success, 2 when settings or facts can't be read.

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
import state  # noqa: E402

Gh = Callable[[list[str]], Any]


class BriefError(Exception):
    """Missing or unreadable settings."""


def key(item: dict) -> str:
    if item.get("repo"):
        return f"{item['repo']}#{item['number']}"
    return f"draft {item.get('title')!r}"


def changes(current: dict, previous: dict) -> list[str]:
    before = {key(i): i for i in previous.get("items", [])}
    after = {key(i): i for i in current.get("items", [])}
    out = []
    for k, new in after.items():
        old = before.get(k)
        if old is None:
            out.append(f"{k} added: {new.get('title')} ({new.get('stage')})")
            continue
        if old.get("stage") != new.get("stage"):
            out.append(f"{k} moved {old.get('stage')} → {new.get('stage')}")
        if old.get("state") != new.get("state"):
            out.append(f"{k} issue {old.get('state')} → {new.get('state')}")
        old_pr, new_pr = old.get("pr"), new.get("pr")
        if new_pr and (not old_pr or old_pr["number"] != new_pr["number"]):
            out.append(f"{k} PR #{new_pr['number']} opened")
        elif new_pr and old_pr:
            if old_pr.get("state") != new_pr.get("state"):
                out.append(f"{k} PR #{new_pr['number']} {old_pr.get('state')} → {new_pr.get('state')}")
            if old_pr.get("ci") != new_pr.get("ci"):
                out.append(f"{k} PR #{new_pr['number']} CI {old_pr.get('ci')} → {new_pr.get('ci')}")
    out += [f"{k} left the board" for k in before if k not in after]
    return out


def attention(current: dict) -> list[str]:
    out = []
    for item in current.get("items", []):
        k, stage, pr = key(item), item.get("stage"), item.get("pr")
        if stage is None:
            out.append(f"{k}: has no stage on the board")
        if pr and pr.get("state") == "OPEN":
            if pr.get("ci") == "fail":
                out.append(f"{k}: CI is red on PR #{pr['number']}")
            elif pr.get("ci") == "pass" and stage == "Review":
                out.append(f"{k}: PR #{pr['number']} is green and in Review; merge on your word")
        if item.get("state") == "CLOSED" and stage not in (None, "Done"):
            out.append(f"{k}: issue is closed but the item is in {stage}")
    return out


def build(current: dict, previous: dict | None) -> dict:
    return {
        "since": previous.get("fetched_at") if previous else None,
        "changes": changes(current, previous) if previous else [],
        "attention": attention(current),
        "facts": current,
    }


def snapshot_path() -> Path:
    return state.home() / "last-brief.json"


def load_config() -> dict:
    path = state.home() / "config.json"
    try:
        config = json.loads(path.read_text())
    except FileNotFoundError as exc:
        raise BriefError(f"no config at {path}; create it with owner and project") from exc
    except json.JSONDecodeError as exc:
        raise BriefError(f"config at {path} isn't valid JSON") from exc
    if not config.get("owner") or not config.get("project"):
        raise BriefError(f"config at {path} needs owner and project")
    return config


def main(argv: list[str] | None = None, gh: Gh = facts.run_gh) -> int:
    parser = argparse.ArgumentParser(description="Facts for lead's brief")
    parser.add_argument("--save", action="store_true", help="save this as the snapshot for the next brief")
    args = parser.parse_args(argv)
    try:
        config = load_config()
        current = facts.gather(config["owner"], str(config["project"]), gh)
        path = snapshot_path()
        previous = json.loads(path.read_text()) if path.exists() else None
        result = build(current, previous)
        if args.save:
            state.write_atomic(path, json.dumps(current, indent=2))
    except (BriefError, facts.FactsError, state.StateError, json.JSONDecodeError) as exc:
        print(f"brief: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
