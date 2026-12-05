#!/usr/bin/env python3
"""The handoff: what the next lead needs that GitHub can't tell it.

A lead writes a draft at `wrap` (or when Tim asks); this script checks it and
only then replaces `$HARNESS_HOME/handoff.md` (default `~/.harness/`) and
appends `handoff written` to `log.md`. The next `brief.py` shows it while it is
unread, and `brief.py --save` marks it read.

Whether the handoff is unread is worked out from `log.md` alone, by line order:
unread when the last `handoff written` line has no `handoff read` line after
it. Never from memory, so neither compaction nor a new chat can make lead miss
or repeat a handoff.

A draft is refused (and nothing written) unless:
- it has each of these as a `## ` heading, each with at least one `- ` bullet
  (`- none` when empty): Sessions in flight, Open gates, Decisions owed,
  What Tim said today, Warnings, Next action;
- it is at most 80 lines;
- every bullet under Sessions in flight and Open gates (other than `- none`)
  starts with an item reference, `owner/repo#N`;
- every open gate names its kind: `- owner/repo#N <kind>: <one line>`, kind one
  of spec-approval, merge, question, refusal, machine;
- no line looks like a secret (the reason names the line, never the text).

Usage:
    handoff.py write FILE   check FILE, then make it the handoff
    handoff.py status       {"state": "unread" | "read" | "none", "written_at", "read_at"}

Exit codes: 0 written or status shown, 1 refused, 2 error (the draft can't be
read, or a write failed).

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import state  # noqa: E402

SECTIONS = ["Sessions in flight", "Open gates", "Decisions owed", "What Tim said today", "Warnings", "Next action"]
MAX_LINES = 80
GATE_KINDS = ("spec-approval", "merge", "question", "refusal", "machine")
WRITTEN, READ = "handoff written", "handoff read"
ITEM_REF = re.compile(r"^- [\w.-]+/[\w.-]+#\d+\b")
GATE = re.compile(r"^- [\w.-]+/[\w.-]+#\d+ ([\w-]+):\s*\S")


class HandoffError(Exception):
    """The draft can't be read, or a write failed."""


def handoff_path() -> Path:
    return state.home() / "handoff.md"


def bullets_by_section(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    current = None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            out.setdefault(current, [])
        elif current is not None and line.startswith("- "):
            out[current].append(line.rstrip())
    return out


def check(text: str) -> list[str]:
    """Every reason the draft can't be the handoff; empty when it can."""
    reasons = []
    count = len(text.splitlines())
    if count > MAX_LINES:
        reasons.append(f"the draft has {count} lines; the limit is {MAX_LINES} (aim for about 60)")
    missing = state.missing_sections(text, SECTIONS)
    reasons += [f"section '## {name}' is missing" for name in missing]
    sections = bullets_by_section(text)
    for name in SECTIONS:
        if name not in missing and not sections.get(name):
            reasons.append(f"section '{name}' has no bullets; write '- none' when it is empty")
    for name in ("Sessions in flight", "Open gates"):
        for bullet in sections.get(name, []):
            if bullet.strip() == "- none":
                continue
            if not ITEM_REF.match(bullet):
                reasons.append(f"a bullet under '{name}' doesn't start with an item reference (owner/repo#N)")
            elif name == "Open gates":
                gate = GATE.match(bullet)
                if not gate or gate.group(1) not in GATE_KINDS:
                    kind = gate.group(1) if gate else "none given"
                    reasons.append(f"an open gate has kind '{kind}'; use one of {', '.join(GATE_KINDS)} "
                                   "as '- owner/repo#N <kind>: <one line>'")
    for number in state.secret_lines(text):
        reasons.append(f"line {number} looks like it holds a secret; remove it")
    return reasons


def status() -> dict:
    written_at = read_at = None
    for entry in state.read_log():
        if entry["text"] == WRITTEN:
            written_at, read_at = entry["at"], None
        elif entry["text"] == READ and written_at is not None:
            read_at = entry["at"]
    if written_at is None:
        return {"state": "none", "written_at": None, "read_at": None}
    return {"state": "read" if read_at else "unread", "written_at": written_at, "read_at": read_at}


def unread() -> dict | None:
    """{"written_at", "text"} of the handoff while it is unread, else None."""
    current = status()
    if current["state"] != "unread":
        return None
    path = handoff_path()
    try:
        text = path.read_text()
    except FileNotFoundError as exc:
        raise state.StateError(f"log.md says a handoff is unread, but {path} is missing") from exc
    return {"written_at": current["written_at"], "text": text}


def mark_read() -> bool:
    """Append `handoff read` when the handoff is unread. True when a line was added."""
    if status()["state"] != "unread":
        return False
    state.append_log(READ)
    return True


def write(draft: str) -> dict:
    try:
        text = Path(draft).read_text()
    except (OSError, UnicodeDecodeError) as exc:
        raise HandoffError(f"can't read the draft {draft}: {exc.__class__.__name__}") from exc
    reasons = check(text)
    if reasons:
        return {"outcome": "refused", "reasons": reasons}
    replaced_unread = status()["state"] == "unread"
    try:
        state.write_atomic(handoff_path(), text)
    except OSError as exc:
        raise HandoffError(f"couldn't write {handoff_path()}; the old handoff is unchanged ({exc})") from exc
    try:
        state.append_log(WRITTEN)
    except OSError as exc:
        raise HandoffError(f"the handoff was written but not logged ({exc}), so `status` doesn't see it "
                           "yet; run `handoff.py write` again to fix it") from exc
    return {"outcome": "written", "lines": len(text.splitlines()), "replaced_unread": replaced_unread}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="lead's handoff to the next lead")
    sub = parser.add_subparsers(dest="command", required=True)
    writer = sub.add_parser("write")
    writer.add_argument("file")
    sub.add_parser("status")
    args = parser.parse_args(argv)
    try:
        result = write(args.file) if args.command == "write" else status()
    except (HandoffError, state.StateError) as exc:
        print(f"handoff: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 1 if result.get("outcome") == "refused" else 0


if __name__ == "__main__":
    sys.exit(main())
