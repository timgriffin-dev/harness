#!/usr/bin/env python3
"""Read the report a step session ends with, and check its claims against GitHub.

Every step session (spec, build, review, ship) ends its last message with exactly
one report block:

    ```lead-report
    {
      "item": "owner/repo#12",
      "step": "spec" | "build" | "review" | "ship",
      "result": "done" | "blocked" | "needs-decision",
      "branch": "feature" | null,
      "pr": 7 | null,
      "evals": {"passed": 5, "failed": 0},
      "summary": "One or two sentences.",
      "questions": ["Anything only a person can answer."],
      "followups": [{"repo": "owner/repo", "title": "...", "why": "one line"}],
      "findings": {"must_fix": 0, "nits": 2, "commit": "abc1234"}
    }
    ```

`followups` is optional on every step: follow-ups for lead to file with
`add.py --new`. `findings` belongs to a review only, and a done review needs it.

lead never believes a report on its own word. This script checks it:

- A named PR must exist, be open or merged, be on the named branch, and close the item.
- A "done" build, review or ship needs a PR whose CI checks are green.
  No checks at all is not green.
- A "done" spec needs its branch to exist on GitHub, and every eval it counts
  shown failing first: `passed == 0` and `failed > 0`. A spec counts only the
  evals that must fail first; regression guards that already pass are marked
  in the spec's table and named in the summary, not counted.
- A "done" build, review or ship can't also say evals failed.
- A spec or build, whatever its result, never names the repo's default branch:
  that work belongs on a branch of its own. A default branch that can't be
  read is a reject too.
- A "done" review needs `findings`, and its `commit` must be the PR's head
  (at least 7 hex characters, a prefix of `headRefOid`). Must-fix findings
  don't make it a reject: lead routes them back to a build.

Usage:
    report.py check [--record] FILE    (or - for stdin)

`answered` is optional too: answers Tim gave in that step session,
`[{"kind": "spec-approval" | "question" | "machine", "said", "at"}]`, with
`impact` and `miss` on a spec-approval. A merge or refusal answer is a reject:
a merge is answered only in the lead chat with "merge #N".

With `--record`, the verdict is written to the item file (see `record`). Without
it, nothing is written.

Prints {"verdict": "accept" | "reject" | "wait", "reasons": [...], "report": {...}}.
Exit codes: 0 accept, 1 reject, 3 wait (CI still running), 2 no readable report.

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
import state  # noqa: E402

STEPS = {"spec", "build", "review", "ship"}
RESULTS = {"done", "blocked", "needs-decision"}
NEEDS_GREEN_CI = {"build", "review", "ship"}
OWN_BRANCH = {"spec", "build"}
FIELDS = {"item", "step", "result", "branch", "pr", "evals", "summary", "questions"}
OPTIONAL = {"followups", "findings", "answered"}
ANSWER_KINDS = {"spec-approval", "question", "machine"}
NEVER_ANSWERED = {"merge", "refusal"}
ANSWER_KEYS = {"kind", "said", "at"}
RATINGS = {"impact", "miss"}
NOT_A_MERGE = ("a merge is answered only in the lead chat with 'merge #N';"
               " a relayed or in-session approval is never a merge answer")
FOLLOWUP_KEYS = {"repo", "title", "why"}
FINDINGS_KEYS = {"must_fix", "nits", "commit"}
REPO = re.compile(r"^[\w.-]+/[\w.-]+$")
SHA = re.compile(r"^[0-9a-f]{7,40}$")
ITEM = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$")
BLOCK = re.compile(r"```lead-report\n(.*?)\n```", re.DOTALL)
PR_JSON = "number,url,state,headRefOid,headRefName,closingIssuesReferences,statusCheckRollup"

Gh = Callable[[list[str]], Any]


class ReportError(Exception):
    """No report, more than one, or one that doesn't match the format."""


def is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def valid_followups(value: Any) -> bool:
    if not isinstance(value, list):
        return False
    for item in value:
        if not (isinstance(item, dict) and set(item) == FOLLOWUP_KEYS):
            return False
        if not all(isinstance(item[k], str) and item[k].strip() for k in FOLLOWUP_KEYS):
            return False
        if not REPO.match(item["repo"]):
            return False
    return True


def valid_findings(value: Any) -> bool:
    return (isinstance(value, dict) and set(value) == FINDINGS_KEYS
            and is_count(value["must_fix"]) and is_count(value["nits"])
            and isinstance(value["commit"], str))


def valid_answered(value: Any) -> bool:
    """[{"kind", "said", "at"}], plus "impact" and "miss" on a spec-approval only."""
    if not isinstance(value, list):
        return False
    for entry in value:
        if not isinstance(entry, dict) or entry.get("kind") not in ANSWER_KINDS | NEVER_ANSWERED:
            return False
        keys = ANSWER_KEYS | RATINGS if entry["kind"] == "spec-approval" else ANSWER_KEYS
        if set(entry) != keys:
            return False
        if not all(isinstance(entry[k], str) and entry[k].strip() for k in ("said", "at")):
            return False
        if entry["kind"] == "spec-approval" and not (entry["impact"] in gates.IMPACT and entry["miss"] in gates.MISS):
            return False
    return True


def parse_report(text: str) -> dict:
    blocks = BLOCK.findall(text or "")
    if not blocks:
        raise ReportError("no lead-report block found")
    if len(blocks) > 1:
        raise ReportError(f"{len(blocks)} lead-report blocks found; a step ends with exactly one")
    try:
        rep = json.loads(blocks[0])
    except json.JSONDecodeError as exc:
        raise ReportError(f"the report isn't valid JSON: {exc}") from exc
    if not isinstance(rep, dict):
        raise ReportError("the report must be a JSON object")
    missing, unknown = FIELDS - set(rep), set(rep) - FIELDS - OPTIONAL
    if missing:
        raise ReportError(f"missing field(s): {', '.join(sorted(missing))}")
    if unknown:
        raise ReportError(f"unknown field(s): {', '.join(sorted(unknown))}")
    problems = []
    if not isinstance(rep["item"], str) or not ITEM.match(rep["item"]):
        problems.append("item must look like owner/repo#12")
    if rep["step"] not in STEPS:
        problems.append(f"step must be one of {sorted(STEPS)}")
    if rep["result"] not in RESULTS:
        problems.append(f"result must be one of {sorted(RESULTS)}")
    if rep["branch"] is not None and not isinstance(rep["branch"], str):
        problems.append("branch must be text or null")
    if rep["pr"] is not None and not (isinstance(rep["pr"], int) and not isinstance(rep["pr"], bool) and rep["pr"] > 0):
        problems.append("pr must be a PR number or null")
    evals = rep["evals"]
    if not (isinstance(evals, dict) and set(evals) == {"passed", "failed"} and all(is_count(v) for v in evals.values())):
        problems.append('evals must be {"passed": N, "failed": N} with whole numbers')
    if not isinstance(rep["summary"], str):
        problems.append("summary must be text")
    if not (isinstance(rep["questions"], list) and all(isinstance(q, str) for q in rep["questions"])):
        problems.append("questions must be a list of text")
    if "followups" in rep and not valid_followups(rep["followups"]):
        problems.append('followups must be a list of {"repo": "owner/repo", "title": "...", "why": "..."}'
                        " with non-empty text and no other keys")
    if "findings" in rep:
        if rep["step"] != "review":
            problems.append("only a review reports findings")
        elif not valid_findings(rep["findings"]):
            problems.append('findings must be {"must_fix": N, "nits": N, "commit": "<sha>"} with whole numbers')
    if "answered" in rep and not valid_answered(rep["answered"]):
        problems.append('answered must be a list of {"kind", "said", "at"} (kind spec-approval, question or'
                        ' machine), with "impact" and "miss" ratings on a spec-approval only')
    if problems:
        raise ReportError("; ".join(problems))
    return rep


def check_report(rep: dict, gh: Gh = facts.run_gh) -> dict:
    repo, number = ITEM.match(rep["item"]).groups()
    number = int(number)
    done = rep["result"] == "done"
    reasons: list[str] = []
    waiting = False

    passed, failed = rep["evals"]["passed"], rep["evals"]["failed"]
    if done and rep["step"] == "spec":
        if passed > 0:
            reasons.append(f"a done spec shows every eval failing first, but {passed} eval(s) already pass"
                           " (count only failing-first evals; name passing guards in the summary)")
        elif failed == 0:
            reasons.append("a done spec needs evals, shown failing first; it reports none")
    elif done and failed > 0:
        reasons.append(f"says done but reports {failed} failing eval(s)")

    if rep["pr"] is not None:
        try:
            pr = gh(["pr", "view", str(rep["pr"]), "-R", repo, "--json", PR_JSON])
        except facts.FactsError as exc:
            pr = None
            reasons.append(f"PR #{rep['pr']} could not be found in {repo} ({exc})")
        if pr is not None:
            if pr.get("state") == "CLOSED":
                reasons.append(f"PR #{rep['pr']} was closed without merging")
            if rep["branch"] and pr.get("headRefName") != rep["branch"]:
                reasons.append(f"PR #{rep['pr']} is on branch {pr.get('headRefName')!r}, not {rep['branch']!r}")
            closes = {ref.get("number") for ref in pr.get("closingIssuesReferences") or []}
            if number not in closes:
                reasons.append(f"PR #{rep['pr']} doesn't close {rep['item']}")
            if done and rep["step"] in NEEDS_GREEN_CI:
                ci = facts.ci_result(pr.get("statusCheckRollup"))
                if ci == "fail":
                    reasons.append(f"CI is red on PR #{rep['pr']}")
                elif ci == "none":
                    reasons.append(f"no CI checks ran on PR #{rep['pr']}; evals must run in CI")
                elif ci == "pending":
                    waiting = True
            if "findings" in rep:
                sha = rep["findings"]["commit"].lower()
                head = (pr.get("headRefOid") or "").lower()
                if not SHA.match(sha):
                    reasons.append(f"findings.commit {sha!r} must be at least 7 hex characters of a commit")
                elif not head.startswith(sha):
                    reasons.append(f"the review is of commit {sha}, but PR #{rep['pr']}'s head is {head[:12] or 'unknown'};"
                                   " review the head commit")
    elif done and rep["step"] in NEEDS_GREEN_CI:
        reasons.append(f"a done {rep['step']} needs a PR")

    if rep["step"] in OWN_BRANCH and rep["branch"]:
        try:
            default = (gh(["api", f"repos/{repo}"]) or {}).get("default_branch")
        except facts.FactsError as exc:
            default = None
            reasons.append(f"{repo}'s default branch could not be read ({exc})")
        else:
            if not default:
                reasons.append(f"{repo}'s default branch could not be read")
        if default and rep["branch"] == default:
            reasons.append(f"a {rep['step']} works on a branch of its own, but {rep['branch']!r}"
                           f" is {repo}'s default branch")

    for entry in rep.get("answered") or []:
        if entry["kind"] in NEVER_ANSWERED:
            reasons.append(f"answered holds a {entry['kind']} answer: {NOT_A_MERGE}")
        if state.secret_lines(entry["said"]):
            reasons.append(f"an answered {entry['kind']} looks like it holds a secret; leave it out")

    if done and rep["step"] == "review" and "findings" not in rep:
        reasons.append("a done review needs findings: must_fix, nits and the commit it reviewed")

    if done and rep["step"] == "spec":
        if not rep["branch"]:
            reasons.append("a done spec needs the branch it was committed on")
        else:
            try:
                gh(["api", f"repos/{repo}/branches/{rep['branch']}"])
            except facts.FactsError:
                reasons.append(f"branch {rep['branch']!r} isn't on GitHub (pushed?)")

    verdict = "reject" if reasons else "wait" if waiting else "accept"
    return {"verdict": verdict, "reasons": reasons, "report": rep}


def record(result: dict) -> list[str]:
    """Write a checked report's verdict to its item file; one line per change.

    Every verdict sets last_report. A reject counts up `rejects` (two in a row
    is a refusal gate) and an accept resets it; a wait leaves it alone. Only an
    accept records questions, a review's findings and Tim's answers.
    """
    rep, verdict = result["report"], result["verdict"]
    repo, number = ITEM.match(rep["item"]).groups()
    key = state.item_id(repo, int(number))
    fields = state.read_item(key)["fields"]
    changes: dict = {"repo": repo, "number": int(number), "last_report": verdict}
    lines = [f"last_report {verdict}"]
    if verdict == "reject":
        changes["rejects"] = (fields.get("rejects") or 0) + 1
        lines.append(f"rejects {changes['rejects']}")
    elif verdict == "accept":
        changes["rejects"] = 0
        where = f"{rep['step']} session"
        answers = []
        for entry in rep.get("answered") or []:
            said = " ".join(entry["said"].split())
            if entry["kind"] == "spec-approval":
                changes["approval"] = {"said": said, "at": entry["at"], "where": where,
                                       "impact": entry["impact"], "miss": entry["miss"]}
            elif entry["kind"] == "machine":
                changes["machine"] = []
            answers.append(f"{entry['kind']} answered in {where}: {said}")
        # The report's questions replace the old ones (answered or not).
        changes["questions"] = list(rep["questions"])
        if rep["questions"] or fields.get("questions"):
            lines.append(f"questions {len(rep['questions'])}")
        findings = rep.get("findings")
        if rep["step"] == "review" and findings:
            changes["review"] = {"commit": findings["commit"], "must_fix": findings["must_fix"],
                                 "nits": findings["nits"]}
            lines.append(f"review of {findings['commit']}: {findings['must_fix']} must-fix, {findings['nits']} nits")
        lines += answers
    state.update_item(key, **changes)
    state.add_log(key, f"report from {rep['step']}: {verdict}")
    for line in lines:
        if " answered in " in line:
            state.add_log(key, line)
    return lines


def redacted(rep: dict) -> dict:
    """The report to print: a secret-looking `said` is replaced, never echoed."""
    if not any(state.secret_lines(entry["said"]) for entry in rep.get("answered") or []):
        return rep
    answered = [{**entry, "said": "[left out: looks like a secret]"} if state.secret_lines(entry["said"]) else entry
                for entry in rep["answered"]]
    return {**rep, "answered": answered}


EXIT = {"accept": 0, "reject": 1, "wait": 3}


def main(argv: list[str] | None = None, gh: Gh = facts.run_gh, stdin=None) -> int:
    parser = argparse.ArgumentParser(description="Check a step's lead-report against GitHub")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check")
    check.add_argument("--record", action="store_true",
                       help="write the verdict, questions, findings and Tim's answers to the item file")
    check.add_argument("file", help="file holding the session's last message, or - for stdin")
    args = parser.parse_args(argv)
    try:
        text = (stdin or sys.stdin).read() if args.file == "-" else Path(args.file).read_text()
        rep = parse_report(text)
    except (ReportError, OSError) as exc:
        print(f"report: {exc}", file=sys.stderr)
        return 2
    result = check_report(rep, gh=gh)
    if args.record:
        try:
            result["recorded"] = record(result)
        except state.StateError as exc:
            print(f"report: {exc}", file=sys.stderr)
            return 2
    result = {**result, "report": redacted(rep)}
    print(json.dumps(result, indent=2))
    return EXIT[result["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
