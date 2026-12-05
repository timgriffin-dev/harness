#!/usr/bin/env python3
"""The facts behind lead's `brief`: what changed since the last brief, and what needs attention.

Reads lead's own state first (spec 004): Tim's `norms.md`, then the last
lead's handoff while it is unread. Then reads the board fresh from GitHub
(facts.py), compares it with the snapshot saved at the last brief, and prints:

    {"norms": "<norms.md text>" | null,
     "handoff": {"written_at": "...", "text": "..."} | null,   (only while unread)
     "since": "<time of last saved brief>" | null,
     "changes": ["o/r#12 moved Spec → Build", ...],
     "attention": ["o/r#12: CI is red on PR #7", ...],
     "gates": [{"item": "o/r#12", "kind": "merge", "detail": "..."}, ...],  (see gates.py)
     "facts": {...the full facts.py output...},
     "projects": ["owner/repo", ...],     (config repos with a project file; read with project.py show)
     "notes": ["no norms.md at <path>; Tim writes it"]}

The model writes the brief itself from this: the gates Tim needs to answer,
with a recommendation each, and what lead plans to start. This script only
supplies facts, so the brief never relies on memory. `gates` comes from
gates.compute over the facts and the item files of board items, which are
local: no gh calls beyond the board read and one PR and one issue list per repo.

Settings come from `$HARNESS_HOME/config.json` (default `~/.harness/`):
    {"owner": "github-user", "project": "2"}

Usage:
    brief.py           look, without changing the saved snapshot
    brief.py --save    look, then save this as the new snapshot (do this when Tim has seen it);
                       an unread handoff shown in this run is then marked read, unless this
                       session wrote it (same $CLAUDE_CODE_SESSION_ID, see handoff.py)

Either way, when the unread handoff was written by this session, the notes say
"handoff left unread: this session wrote it; ...". A plain run never marks it read.

This script never writes `norms.md` or `projects/`.

Exit codes: 0 on success, 2 when settings or facts can't be read.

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
import handoff  # noqa: E402
import state  # noqa: E402

Gh = Callable[[list[str]], Any]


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


def attention(current: dict, fields_by_item: dict | None = None) -> list[str]:
    """lead's own work. A green PR in Review with a clean review of its head is a merge gate, not a line here."""
    fields_by_item = fields_by_item or {}
    out = []
    for item in current.get("items", []):
        k, stage, pr = key(item), item.get("stage"), item.get("pr")
        if stage is None:
            out.append(f"{k}: has no stage on the board")
        if pr and pr.get("state") == "OPEN":
            if pr.get("ci") == "fail":
                out.append(f"{k}: CI is red on PR #{pr['number']}")
            elif (pr.get("ci") == "pass" and stage == "Review"
                  and not gates.clean_review_of(fields_by_item.get(k) or {}, pr.get("head"))):
                head = (pr.get("head") or "")[:7] or "its head"
                out.append(f"{k}: PR #{pr['number']} is green but has no clean review of {head}")
        if item.get("state") == "CLOSED" and stage not in (None, "Done"):
            out.append(f"{k}: issue is closed but the item is in {stage}")
    return out


def build(current: dict, previous: dict | None, fields_by_item: dict | None = None) -> dict:
    fields_by_item = fields_by_item or {}
    return {
        "since": previous.get("fetched_at") if previous else None,
        "changes": changes(current, previous) if previous else [],
        "attention": attention(current, fields_by_item),
        "gates": gates.compute(current, fields_by_item),
        "facts": current,
    }


def board_fields(current: dict) -> dict:
    """Item-file fields for each board item, keyed `owner/repo#N`. Local files only."""
    out = {}
    for item in current.get("items", []):
        if item.get("repo") and item.get("number") is not None:
            out[key(item)] = state.read_item(state.item_id(item["repo"], item["number"]))["fields"]
    return out


HANDOFF_GATE = re.compile(r"^- ([\w.-]+/[\w.-]+#\d+) machine:")


def handoff_gate_notes(unread: dict | None, fields_by_item: dict) -> list[str]:
    """A note for each machine gate the unread handoff lists that no item file records."""
    if not unread:
        return []
    notes = []
    for _, bullet in handoff.bullets_by_section(unread["text"]).get("Open gates", []):
        found = HANDOFF_GATE.match(bullet)
        if found and not (fields_by_item.get(found.group(1)) or {}).get("machine"):
            notes.append(f"handoff lists a machine gate for {found.group(1)} that no item file records;"
                         " record it with gates.py open or drop it")
    return notes


def norms_path() -> Path:
    return state.home() / "norms.md"


def project_path(repo: str) -> Path:
    return state.home() / "projects" / f"{repo.replace('/', '--')}.md"


def lead_state(config: dict) -> tuple[dict, list, list]:
    """(the norms/handoff keys, the repos with a project file, notes about state files)."""
    notes = []
    path = norms_path()
    norms = path.read_text() if path.exists() else None
    if norms is None:
        notes.append(f"no norms.md at {path}; Tim writes it")
    repos = config.get("repos") if isinstance(config.get("repos"), dict) else {}
    projects = [repo for repo in repos if project_path(str(repo)).is_file()]
    return {"norms": norms, "handoff": handoff.unread()}, projects, notes


def mark_handoff_read(session: str | None) -> str | None:
    """On --save: mark the shown handoff read, unless this session wrote it. A note when it didn't."""
    allowed, note = handoff.readable_by(session)
    if allowed:
        handoff.mark_read()
    return note


def snapshot_path() -> Path:
    return state.home() / "last-brief.json"


def main(argv: list[str] | None = None, gh: Gh = facts.run_gh) -> int:
    parser = argparse.ArgumentParser(description="Facts for lead's brief")
    parser.add_argument("--save", action="store_true", help="save this as the snapshot for the next brief")
    args = parser.parse_args(argv)
    try:
        config = state.load_config()
        current = facts.gather(config["owner"], str(config["project"]), gh)
        path = snapshot_path()
        previous = json.loads(path.read_text()) if path.exists() else None
        head, projects, notes = lead_state(config)
        fields_by_item = board_fields(current)
        notes += handoff_gate_notes(head["handoff"], fields_by_item)
        result = {**head, **build(current, previous, fields_by_item), "projects": projects, "notes": notes}
        if args.save:
            state.write_atomic(path, json.dumps(current, indent=2))
            if result["handoff"] is not None:
                note = mark_handoff_read(handoff.current_session())
                if note:
                    result["notes"].append(note)
        elif result["handoff"] is not None:
            # A plain run marks nothing, but still says when this session wrote the
            # handoff, so the lead skill can skip Picking up.
            session = handoff.current_session()
            allowed, note = handoff.readable_by(session)
            if not allowed and session is not None and note:
                result["notes"].append(note)
    except (facts.FactsError, state.StateError, handoff.HandoffError, json.JSONDecodeError,
            OSError, UnicodeDecodeError) as exc:
        print(f"brief: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
