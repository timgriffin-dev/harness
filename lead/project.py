#!/usr/bin/env python3
"""lead's view of one repo: goal, priority order, standing rules, warnings.

One file per repo, `$HARNESS_HOME/projects/<owner--repo>.md` (default
`~/.harness/`). lead reads it when that repo comes up. It writes one only after
Tim approves the exact text; this script can't see his yes, so the lead skill
holds that rule and this script holds the mechanics.

- The repo must be a key of the config's `repos`, compared case-insensitively
  as in add.py; the file is named by the config's spelling.
- The text needs `## Goal`, `## Priority`, `## Standing rules` and
  `## Warnings` sections, and no line may look like a secret.
- A write replaces the file atomically, then appends
  `project <owner--repo> updated` to `log.md`.

Usage:
    project.py show owner/repo         {"repo", "path", "text": <text> | null}
    project.py write owner/repo FILE   {"outcome": "written" | "refused", ...}

Exit codes: 0 shown or written, 1 refused (writes nothing), 2 error (no
config, a bad reference, an unreadable file or a failed write).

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

SECTIONS = ["Goal", "Priority", "Standing rules", "Warnings"]
REPO = re.compile(r"^[\w-][\w.-]*/[\w-][\w.-]*$")


class ProjectError(Exception):
    """No config, a bad reference, or a file that can't be read or written."""


def refused(reasons: list[str]) -> dict:
    return {"outcome": "refused", "reasons": reasons}


def configured(ref: str) -> str | None:
    """The config's spelling of `ref`, or None when it isn't one of the repos."""
    if not REPO.match(ref or "") or ".." in ref:
        raise ProjectError(f"repo must look like owner/name, got {ref!r}")
    repos = state.load_config().get("repos")
    if not isinstance(repos, dict):
        raise ProjectError("config needs repos: {\"owner/name\": \"~/code/name\"}")
    for repo in repos:
        if str(repo).lower() == ref.lower():
            return str(repo)
    return None


def path_for(repo: str) -> Path:
    return state.home() / "projects" / f"{repo.replace('/', '--')}.md"


def unconfigured(ref: str) -> dict:
    return refused([f"{ref} isn't one of the repos in config"])


def show(ref: str) -> dict:
    repo = configured(ref)
    if repo is None:
        return unconfigured(ref)
    path = path_for(repo)
    return {"repo": repo, "path": str(path), "text": path.read_text() if path.exists() else None}


def write(ref: str, draft: str) -> dict:
    repo = configured(ref)
    if repo is None:
        return unconfigured(ref)
    try:
        text = Path(draft).read_text()
    except (OSError, UnicodeDecodeError) as exc:
        raise ProjectError(f"can't read {draft}: {exc.__class__.__name__}") from exc
    reasons = [f"section '## {name}' is missing" for name in state.missing_sections(text, SECTIONS)]
    reasons += [f"line {n} looks like it holds a secret; remove it" for n in state.secret_lines(text)]
    if reasons:
        return refused(reasons)
    path = path_for(repo)
    try:
        state.write_atomic(path, text)
    except OSError as exc:
        raise ProjectError(f"couldn't write {path}; the old file is unchanged ({exc})") from exc
    slug = repo.replace("/", "--")
    try:
        state.append_log(f"project {slug} updated")
    except OSError as exc:
        raise ProjectError(f"{path} was written but not logged ({exc}); run the write again") from exc
    return {"outcome": "written", "repo": repo, "path": str(path)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="lead's per-repo project files")
    sub = parser.add_subparsers(dest="command", required=True)
    shower = sub.add_parser("show")
    shower.add_argument("repo")
    writer = sub.add_parser("write")
    writer.add_argument("repo")
    writer.add_argument("file")
    args = parser.parse_args(argv)
    try:
        result = show(args.repo) if args.command == "show" else write(args.repo, args.file)
    except (ProjectError, state.StateError, OSError, UnicodeDecodeError) as exc:
        print(f"project: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 1 if result.get("outcome") == "refused" else 0


if __name__ == "__main__":
    sys.exit(main())
