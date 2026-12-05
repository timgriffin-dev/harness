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

Each write records the session that wrote it: `handoff written by <session>`.
The session is `--session`, else `$CLAUDE_CODE_SESSION_ID`, which Claude Code
sets for every command a session runs; with neither, the write is an error.
`brief.py --save` marks the handoff read only from a different session, so a
handoff written mid-chat survives that lead's own later briefs.

A draft is refused (and nothing written) unless:
- it has each of these as a `## ` heading, each with at least one `- ` bullet
  (`- none` when empty): Sessions in flight, Open gates, Decisions owed,
  What Tim said today, Warnings, Next action;
- it is at most 80 lines;
- every bullet under Sessions in flight and Open gates, indented ones too
  (other than `- none`, any case), starts with an item reference, `owner/repo#N`;
- every open gate names its kind: `- owner/repo#N <kind>: <one line>`, and the
  kind is `machine`: brief.py works out spec-approval, merge, question and
  refusal gates from facts and item files (spec 006), so those are refused;
- no line looks like a secret.
Reasons name sections, line numbers and fixed wording; never text from the draft.

Usage:
    handoff.py write [--session ID] FILE   check FILE, then make it the handoff
    handoff.py status   {"state": "unread" | "read" | "none", "written_at", "written_by", "read_at"}

Exit codes: 0 written or status shown, 1 refused, 2 error (the draft can't be
read, or a write failed).

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import state  # noqa: E402

SECTIONS = ["Sessions in flight", "Open gates", "Decisions owed", "What Tim said today", "Warnings", "Next action"]
MAX_LINES = 80
GATE_KINDS = ("spec-approval", "merge", "question", "refusal", "machine")
# brief.py works these out from facts and item files (spec 006); only machine gates stay here.
COMPUTED_KINDS = ("spec-approval", "merge", "question", "refusal")
WRITTEN, READ = "handoff written", "handoff read"
WRITTEN_LINE = re.compile(r"^handoff written(?: by (\S+))?$")
SESSION_VAR = "CLAUDE_CODE_SESSION_ID"
SESSION = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
BULLET = re.compile(r"^\s*- ")
ITEM_REF = re.compile(r"^- [\w.-]+/[\w.-]+#\d+\b")
GATE = re.compile(r"^- [\w.-]+/[\w.-]+#\d+ ([\w-]+):\s*\S")


class HandoffError(Exception):
    """The draft can't be read, or a write failed."""


def handoff_path() -> Path:
    return state.home() / "handoff.md"


def current_session(explicit: str | None = None) -> str | None:
    """The session running this command: `--session`, else Claude Code's own id. None when unknown."""
    value = (explicit if explicit is not None else os.environ.get(SESSION_VAR, "")).strip()
    if not value:
        return None
    if not SESSION.match(value):
        raise HandoffError("the session id must be letters, digits, '.', '_', ':' or '-'")
    return value


def bullets_by_section(text: str) -> dict[str, list[tuple[int, str]]]:
    """Each section's bullets, indented ones too, as (line number, bullet without indent)."""
    out: dict[str, list[tuple[int, str]]] = {}
    current = None
    for number, line in enumerate(text.splitlines(), 1):
        if line.startswith("## "):
            current = line[3:].strip()
            out.setdefault(current, [])
        elif current is not None and BULLET.match(line):
            out[current].append((number, line.strip()))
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
        for number, bullet in sections.get(name, []):
            if bullet.lower() == "- none":
                continue
            if not ITEM_REF.match(bullet):
                reasons.append(f"line {number}, under '{name}', doesn't start with an item reference (owner/repo#N)")
            elif name == "Open gates":
                gate = GATE.match(bullet)
                if not gate or gate.group(1) not in GATE_KINDS:
                    reasons.append(f"line {number}, an open gate, doesn't name a known kind; write "
                                   f"'- owner/repo#N <kind>: <one line>' with kind one of {', '.join(GATE_KINDS)}")
                elif gate.group(1) in COMPUTED_KINDS:
                    reasons.append(f"line {number}: brief.py works out {gate.group(1)} gates;"
                                   " leave them out of the handoff")
    for number in state.secret_lines(text):
        reasons.append(f"line {number} looks like it holds a secret; remove it")
    return reasons


def status() -> dict:
    written_at = written_by = read_at = None
    for entry in state.read_log():
        written = WRITTEN_LINE.match(entry["text"])
        if written:
            written_at, written_by, read_at = entry["at"], written.group(1), None
        elif entry["text"] == READ and written_at is not None:
            read_at = entry["at"]
    if written_at is None:
        return {"state": "none", "written_at": None, "written_by": None, "read_at": None}
    return {"state": "read" if read_at else "unread", "written_at": written_at,
            "written_by": written_by, "read_at": read_at}


def unread() -> dict | None:
    """{"written_at", "text"} of the handoff while it is unread, else None."""
    current = status()
    if current["state"] != "unread":
        return None
    path = handoff_path()
    try:
        text = path.read_text()
    except FileNotFoundError as exc:
        raise state.StateError(f"log.md says a handoff is unread, but {path} is missing; "
                               "run `handoff.py write` again to restore it") from exc
    return {"written_at": current["written_at"], "text": text}


def mark_read() -> bool:
    """Append `handoff read` when the handoff is unread. True when a line was added."""
    if status()["state"] != "unread":
        return False
    state.append_log(READ)
    return True


def readable_by(session: str | None) -> tuple[bool, str | None]:
    """Whether `session` may mark the unread handoff read, and a note when it may not.

    Never the session that wrote it, so a mid-chat handoff isn't lost if Tim
    archives that chat without `wrap`. An old line with no writer can be marked
    by anyone; a recorded writer needs a known, different session.
    """
    writer = status()["written_by"]
    if writer is None:
        return True, None
    if session is None:
        return False, (f"handoff left unread: this session's id is unknown (no ${SESSION_VAR}), "
                       "so it can't be told apart from the one that wrote it")
    if session == writer:
        return False, "handoff left unread: this session wrote it; a fresh lead marks it read"
    return True, None


def write(draft: str, session: str | None = None) -> dict:
    writer = current_session(session)
    if writer is None:
        raise HandoffError(f"can't tell which session is writing: pass --session or set ${SESSION_VAR}")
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
        state.append_log(f"{WRITTEN} by {writer}")
    except OSError as exc:
        raise HandoffError(f"the handoff was written but not logged ({exc}), so `status` doesn't see it "
                           "yet; run `handoff.py write` again to fix it") from exc
    return {"outcome": "written", "lines": len(text.splitlines()), "replaced_unread": replaced_unread}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="lead's handoff to the next lead")
    sub = parser.add_subparsers(dest="command", required=True)
    writer = sub.add_parser("write")
    writer.add_argument("--session", help=f"the writing session's id (default: ${SESSION_VAR})")
    writer.add_argument("file")
    sub.add_parser("status")
    args = parser.parse_args(argv)
    try:
        result = write(args.file, args.session) if args.command == "write" else status()
    except (HandoffError, state.StateError, OSError, UnicodeDecodeError) as exc:
        print(f"handoff: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 1 if result.get("outcome") == "refused" else 0


if __name__ == "__main__":
    sys.exit(main())
