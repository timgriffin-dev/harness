"""A throwaway Claude Code setup for installing harness as a plugin (spec 002).

Used by install_check.py (E6) and update_check.py (E7). Everything happens in
a temp folder: its own CLAUDE_CONFIG_DIR, so your real settings and installed
plugins are never touched; a git copy of this harness checkout as the
marketplace; and a small second repo that installs the plugin. Installing from
a local marketplace needs no login and no model calls.

Needs the `claude` CLI on PATH. Missing it is a failure, never a skip.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[2]
PLUGIN_ID = "harness@harness"

SECOND_REPO_EVALS = """
[[eval]]
id = "P1"
checks = "passes only inside the second repo (it has the marker file)"
run = "test -f marker.txt"
timeout = 30

[[eval]]
id = "F1"
checks = "always fails"
run = "exit 3"
timeout = 30
"""

GIT_ID = ["-c", "user.name=harness-eval", "-c", "user.email=harness-eval@example.invalid"]


def copy_tracked(src: Path, dest: Path) -> None:
    """Copy what a GitHub install would get: only the files git tracks in src.

    Untracked files (a local `.claude/worktrees/`, scratch files) stay out. When
    src is not a git checkout (the eval runner's temp copy, which it already
    built from git's file list), everything but .git and caches is copied.
    """
    try:
        out = subprocess.run(["git", "ls-files", "-z", "--cached"], cwd=src,
                             capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        shutil.copytree(src, dest, symlinks=True,
                        ignore=shutil.ignore_patterns(".git", "__pycache__"))
        return
    dest.mkdir(parents=True, exist_ok=True)
    for name in filter(None, out.decode().split("\0")):
        source = src / name
        if not source.exists() and not source.is_symlink():
            continue  # deleted in the working tree but not yet staged
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target, follow_symlinks=False)


class CheckFailed(Exception):
    pass


def check(ok: bool, message: str) -> None:
    print(("ok    " if ok else "FAIL  ") + message)
    if not ok:
        raise CheckFailed(message)


class Sandbox:
    def __init__(self) -> None:
        if shutil.which("claude") is None:
            raise CheckFailed("the claude CLI is not on PATH")
        self.tmp = Path(tempfile.mkdtemp(prefix="harness-plugin-"))
        self.config = self.tmp / "claude-config"
        self.config.mkdir()
        self.env = {**os.environ, "CLAUDE_CONFIG_DIR": str(self.config)}
        self.marketplace = self.tmp / "harness"
        self.repo = self.tmp / "second-repo"

    def close(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run(self, args: list[str], cwd: Path, timeout: int = 120) -> subprocess.CompletedProcess:
        r = subprocess.run(args, cwd=cwd, env=self.env, capture_output=True, text=True,
                           timeout=timeout, stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            sys.stdout.write(f"$ {' '.join(args)}  (exit {r.returncode})\n{r.stdout}{r.stderr}\n")
        return r

    def git(self, *args: str, cwd: Path) -> None:
        r = self.run(["git", *GIT_ID, *args], cwd=cwd)
        if r.returncode != 0:
            raise CheckFailed(f"git {' '.join(args)} failed")

    def make_marketplace(self) -> None:
        """A git copy of this checkout's tracked files, as other repos would fetch it from GitHub."""
        copy_tracked(HARNESS, self.marketplace)
        self.git("init", "-q", cwd=self.marketplace)
        self.git("add", "-A", cwd=self.marketplace)
        self.git("commit", "-qm", "harness snapshot", cwd=self.marketplace)

    def commit_to_marketplace(self, name: str, text: str) -> None:
        (self.marketplace / name).write_text(text)
        self.git("add", "-A", cwd=self.marketplace)
        self.git("commit", "-qm", f"add {name}", cwd=self.marketplace)

    def make_second_repo(self) -> None:
        (self.repo / "evals").mkdir(parents=True)
        (self.repo / "evals" / "evals.toml").write_text(SECOND_REPO_EVALS)
        (self.repo / "marker.txt").write_text("this is the second repo\n")
        self.git("init", "-q", cwd=self.repo)
        self.git("add", "-A", cwd=self.repo)
        self.git("commit", "-qm", "second repo", cwd=self.repo)

    def install(self) -> None:
        r = self.run(["claude", "plugin", "marketplace", "add", str(self.marketplace), "--scope", "project"], cwd=self.repo)
        check(r.returncode == 0, "harness's marketplace is added")
        r = self.run(["claude", "plugin", "install", PLUGIN_ID, "-s", "project"], cwd=self.repo)
        check(r.returncode == 0, f"{PLUGIN_ID} installs into the second repo at project scope")

    def installed(self) -> dict:
        r = self.run(["claude", "plugin", "list", "--json"], cwd=self.repo)
        check(r.returncode == 0, "claude plugin list --json runs")
        entries = [p for p in json.loads(r.stdout) if p.get("id") == PLUGIN_ID]
        check(len(entries) == 1, f"{PLUGIN_ID} is listed once")
        return entries[0]

    def update(self) -> None:
        r = self.run(["claude", "plugin", "marketplace", "update", "harness"], cwd=self.repo)
        check(r.returncode == 0, "the marketplace updates")
        r = self.run(["claude", "plugin", "update", PLUGIN_ID, "-s", "project"], cwd=self.repo)
        check(r.returncode == 0, f"{PLUGIN_ID} update runs")


def main(body) -> int:
    try:
        box = Sandbox()
    except CheckFailed as e:
        print(f"FAIL  {e}")
        return 1
    try:
        body(box)
    except CheckFailed:
        return 1
    finally:
        box.close()
    print("all checks passed")
    return 0
