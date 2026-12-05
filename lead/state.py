#!/usr/bin/env python3
"""lead's memory: one small file per work item, written only by this script.

Item files live in `$HARNESS_HOME/items/` (default `~/.harness/items/`), outside
every repo, so a fresh lead chat can pick up where the last one stopped and no
private detail lands in a public repo.

Each file is readable Markdown: a JSON block of fields, then a log.

    # owner--repo--12

    ```json
    {"stage": "Build", "branch": "feature", "pr": 7, "updated_at": "..."}
    ```

    ## Log

    - 2026-12-04T20:00:00+00:00 spec approved

Writes are atomic: the new file is written in full to a temporary file next to
it, flushed to disk, then swapped in. A write that fails partway leaves the old
file exactly as it was.

Usage:
    state.py list
    state.py show ID
    state.py set ID field=value [field=value ...]
    state.py log ID "what happened"

`set` refuses the gate fields (approval, questions, review, refusal, rejects,
machine): only gates.py, report.py --record, move.py and merge.py write them.

Exit codes: 0 on success, 2 on a refused or unreadable item.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

FIELDS = {"repo", "number", "title", "stage", "step", "spec", "branch", "pr", "session", "last_report", "updated_at",
          "approval", "questions", "review", "refusal", "rejects", "machine"}
# Gate fields (spec 006): written only by gates.py, report.py --record, move.py
# and merge.py, never by `state.py set`, so no gate opens or closes unrecorded.
GATE_FIELDS = {"approval", "questions", "review", "refusal", "rejects", "machine"}
ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,150}$")
FIELDS_BLOCK = re.compile(r"```json\n(.*?)\n```", re.DOTALL)
LOG_LINE = re.compile(r"^- (\S+) (.*)$")


class StateError(Exception):
    """An item id, field or file that can't be trusted."""


def home() -> Path:
    return Path(os.environ.get("HARNESS_HOME") or Path.home() / ".harness")


def load_config() -> dict:
    """lead's settings from `$HARNESS_HOME/config.json`; needs owner and project."""
    path = home() / "config.json"
    try:
        config = json.loads(path.read_text())
    except FileNotFoundError as exc:
        raise StateError(f"no config at {path}; create it with owner and project") from exc
    except json.JSONDecodeError as exc:
        raise StateError(f"config at {path} isn't valid JSON") from exc
    if not isinstance(config, dict) or not config.get("owner") or not config.get("project"):
        raise StateError(f"config at {path} needs owner and project")
    return config


def items_dir() -> Path:
    return home() / "items"


def item_id(repo: str, number: int) -> str:
    """`owner/repo` and an issue number to a file-safe id: `owner--repo--12`."""
    return f"{repo.replace('/', '--')}--{number}"


def path_for(item: str) -> Path:
    if not ID_PATTERN.match(item or "") or ".." in item:
        raise StateError(f"not a valid item id: {item!r}")
    return items_dir() / f"{item}.md"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_item(item: str) -> dict:
    path = path_for(item)
    if not path.exists():
        return {"fields": {}, "log": []}
    text = path.read_text()
    match = FIELDS_BLOCK.search(text)
    if not match:
        raise StateError(f"{path} has no fields block; fix or remove it by hand")
    try:
        fields = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise StateError(f"{path} has an unreadable fields block") from exc
    if not isinstance(fields, dict):
        raise StateError(f"{path} fields block is not an object")
    log = []
    _, _, log_part = text.partition("\n## Log\n")
    for line in log_part.splitlines():
        found = LOG_LINE.match(line)
        if found:
            log.append({"at": found.group(1), "text": found.group(2)})
    return {"fields": fields, "log": log}


def render(item: str, fields: dict, log: list[dict]) -> str:
    lines = [f"# {item}", "", "```json", json.dumps(fields, indent=2, sort_keys=True), "```", "", "## Log", ""]
    lines += [f"- {entry['at']} {entry['text']}" for entry in log]
    return "\n".join(lines) + "\n"


def write_atomic(path: Path, text: str) -> None:
    """Write the whole file to a temp file, flush it to disk, then swap it in."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".tmp")
    try:
        data = text.encode()
        written = 0
        while written < len(data):
            written += os.write(fd, data[written:])
        os.fsync(fd)
        os.close(fd)
        fd = -1
        os.replace(tmp, path)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        Path(tmp).unlink(missing_ok=True)
        raise


# --- lead's own state (spec 004): log.md and the secret check ---------------

LOG_HEADING = "# lead log"

# Things that look like credentials. A backstop for files under $HARNESS_HOME,
# which isn't a repo, so the gitleaks hook never sees them.
SECRET_PATTERNS = [
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"),  # GitHub
    re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}"),  # OpenAI-style
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),  # AWS access key id
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),  # Slack
    re.compile(r"(?i)\b(?:password|passwd|secret|token|api[_-]?key)\s*[:=]\s*\S+"),
]


def log_path() -> Path:
    return home() / "log.md"


def read_log() -> list[dict]:
    """log.md's lines as [{"at", "text"}], in file order (the order that counts)."""
    path = log_path()
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        found = LOG_LINE.match(line)
        if found:
            out.append({"at": found.group(1), "text": found.group(2)})
    return out


def append_log(text: str) -> None:
    """Append one line atomically. Only the lead scripts call this, with fixed texts."""
    path = log_path()
    current = path.read_text() if path.exists() else f"{LOG_HEADING}\n\n"
    if not current.endswith("\n"):
        current += "\n"
    write_atomic(path, current + f"- {now()} {' '.join(text.split())}\n")


def secret_lines(text: str) -> list[int]:
    """1-based numbers of lines that look like they hold a secret. Never the text itself."""
    return [n for n, line in enumerate(text.splitlines(), 1)
            if any(p.search(line) for p in SECRET_PATTERNS)]


def missing_sections(text: str, names: list[str]) -> list[str]:
    """Names from `names` with no `## <name>` heading line in the text."""
    headings = {line[3:].strip() for line in text.splitlines() if line.startswith("## ")}
    return [name for name in names if name not in headings]


def update_item(item: str, **changes) -> dict:
    unknown = set(changes) - FIELDS
    if unknown:
        raise StateError(f"unknown field(s): {', '.join(sorted(unknown))}")
    current = read_item(item)
    fields = {**current["fields"], **changes, "updated_at": now()}
    write_atomic(path_for(item), render(item, fields, current["log"]))
    return fields


def add_log(item: str, text: str) -> None:
    current = read_item(item)
    entry = {"at": now(), "text": " ".join(text.split())}
    write_atomic(path_for(item), render(item, current["fields"], current["log"] + [entry]))


def list_items() -> list[str]:
    if not items_dir().is_dir():
        return []
    return sorted(p.stem for p in items_dir().glob("*.md"))


def parse_value(raw: str):
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="lead's item files")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    show = sub.add_parser("show")
    show.add_argument("id")
    setter = sub.add_parser("set")
    setter.add_argument("id")
    setter.add_argument("pairs", nargs="+", metavar="field=value")
    logger = sub.add_parser("log")
    logger.add_argument("id")
    logger.add_argument("text")
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            print("\n".join(list_items()))
        elif args.command == "show":
            print(json.dumps(read_item(args.id), indent=2))
        elif args.command == "set":
            changes = {}
            for pair in args.pairs:
                key, sep, value = pair.partition("=")
                if not sep:
                    raise StateError(f"expected field=value, got {pair!r}")
                if key in GATE_FIELDS:
                    raise StateError(f"{key} is a gate field; record it with gates.py or report.py --record")
                changes[key] = parse_value(value)
            update_item(args.id, **changes)
        elif args.command == "log":
            add_log(args.id, args.text)
    except StateError as exc:
        print(f"state: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
