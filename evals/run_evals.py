#!/usr/bin/env python3
"""Run a project's evals, each in a throwaway copy of the project.

A project lists its evals in `evals/evals.toml`:

    [[eval]]
    id = "E1"
    checks = "Unit tests pass"      # what it checks, shown in the report
    run = "make test"               # shell command, run from the copy's root
    timeout = 120                   # seconds (optional, default 120)

An eval passes when its command exits 0 within the timeout.

Usage:
    run_evals.py [PROJECT_DIR] [--file PATH] [--only ID ...] [--baseline]

Exit code is 0 when every eval passes (or, with --baseline, when every eval
fails), and 1 otherwise, including when no evals are found.

Standard library only (Python 3.11+ for tomllib).
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_FILE = "evals/evals.toml"
DEFAULT_TIMEOUT = 120
TAIL_LINES = 20


@dataclass
class Case:
    id: str
    run: str
    checks: str = ""
    timeout: float = DEFAULT_TIMEOUT


@dataclass
class Result:
    case: Case
    passed: bool
    exit_code: int | None  # None when it timed out
    seconds: float
    output: str


class EvalFileError(Exception):
    pass


def load_cases(path: Path) -> list[Case]:
    """Read and validate the eval list. Raises EvalFileError on bad input."""
    if not path.is_file():
        raise EvalFileError(f"no eval file at {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise EvalFileError(f"{path}: {e}") from e

    raw = data.get("eval", [])
    if not isinstance(raw, list):
        raise EvalFileError(f"{path}: use [[eval]] tables")

    cases, seen = [], set()
    for i, item in enumerate(raw, 1):
        cid, run = item.get("id"), item.get("run")
        if not isinstance(cid, str) or not cid:
            raise EvalFileError(f"{path}: eval #{i} needs a string 'id'")
        if not isinstance(run, str) or not run.strip():
            raise EvalFileError(f"{path}: eval {cid} needs a 'run' command")
        if cid in seen:
            raise EvalFileError(f"{path}: duplicate eval id {cid}")
        timeout = item.get("timeout", DEFAULT_TIMEOUT)
        if not isinstance(timeout, (int, float)) or timeout <= 0:
            raise EvalFileError(f"{path}: eval {cid} timeout must be a positive number")
        unknown = set(item) - {"id", "run", "checks", "timeout"}
        if unknown:
            raise EvalFileError(f"{path}: eval {cid} has unknown keys {sorted(unknown)}")
        seen.add(cid)
        cases.append(Case(id=cid, run=run, checks=item.get("checks", ""), timeout=timeout))
    return cases


def project_files(root: Path) -> list[Path] | None:
    """Files git would see (tracked + untracked, minus ignored), or None if not a git repo.

    Copying only these keeps build outputs and other ignored files out of the
    copy, so every eval starts from what would be committed.
    """
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=root, capture_output=True, check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    names = [n for n in out.decode().split("\0") if n]
    return [Path(n) for n in names]


def copy_project(root: Path, dest: Path) -> None:
    files = project_files(root)
    if files is None:
        shutil.copytree(root, dest, symlinks=True, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".git"))
        return
    for rel in files:
        src = root / rel
        if not src.exists() and not src.is_symlink():
            continue  # deleted in the working tree but not yet staged
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target, follow_symlinks=False)


def run_case(case: Case, root: Path) -> Result:
    """Run one eval in a fresh temp copy of the project."""
    with tempfile.TemporaryDirectory(prefix=f"eval-{case.id}-", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp) / "project"
        work.mkdir()
        copy_project(root, work)
        log_path = Path(tmp) / "output.log"
        env = {**os.environ, "HARNESS_PROJECT_DIR": str(root)}

        start = time.monotonic()
        # Output goes to a file, not a pipe: a background process the command
        # leaves behind (a build server, say) would keep a pipe open and hang us.
        with open(log_path, "wb") as log:
            proc = subprocess.Popen(
                case.run, shell=True, cwd=work, env=env,
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True,  # own process group, so a timeout kills children too
            )
            try:
                code: int | None = proc.wait(timeout=case.timeout)
            except subprocess.TimeoutExpired:
                _kill_group(proc)
                code = None
        seconds = time.monotonic() - start
        output = log_path.read_text(encoding="utf-8", errors="replace")
        if code is None:
            output += f"\n[timed out after {case.timeout}s]\n"
        return Result(case, passed=(code == 0), exit_code=code, seconds=seconds, output=output)


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, AttributeError):
        proc.kill()
    proc.wait()


def tail(text: str, n: int = TAIL_LINES) -> str:
    lines = text.rstrip().splitlines()
    return "\n".join("    " + line for line in lines[-n:])


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Run a project's evals in throwaway copies.")
    p.add_argument("project", nargs="?", default=".", help="project root (default: .)")
    p.add_argument("--file", help=f"eval file (default: PROJECT/{DEFAULT_FILE})")
    p.add_argument("--only", nargs="+", metavar="ID", help="run only these eval ids")
    p.add_argument("--baseline", action="store_true",
                   help="before the work starts: succeed only if every eval FAILS")
    args = p.parse_args(argv)

    root = Path(args.project).resolve()
    eval_file = Path(args.file).resolve() if args.file else root / DEFAULT_FILE
    try:
        cases = load_cases(eval_file)
    except EvalFileError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    if args.only:
        missing = set(args.only) - {c.id for c in cases}
        if missing:
            print(f"error: unknown eval ids {sorted(missing)}", file=sys.stderr)
            return 1
        cases = [c for c in cases if c.id in args.only]

    if not cases:
        # Finding nothing must never look like success.
        print(f"error: no evals found in {eval_file}", file=sys.stderr)
        return 1

    results = []
    for case in cases:
        r = run_case(case, root)
        results.append(r)
        status = "PASS" if r.passed else ("TIMEOUT" if r.exit_code is None else "FAIL")
        print(f"{status:7} {case.id:6} {r.seconds:6.1f}s  {case.checks}", flush=True)
        if not r.passed and not args.baseline:
            print(tail(r.output), flush=True)

    passed = [r for r in results if r.passed]
    print(f"\n{len(passed)} of {len(results)} passed")
    if args.baseline:
        if passed:
            ids = ", ".join(r.case.id for r in passed)
            print(f"baseline: {ids} already pass, so they don't test the change")
            return 1
        print("baseline: every eval fails before the work, as it should")
        return 0
    return 0 if len(passed) == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
