#!/usr/bin/env python3
"""The gates waiting on Tim, worked out from facts and item files (spec 006).

Tim sees only gates. There are five kinds, in this order:

- `spec-approval`: the item is in **Spec** and its file has no `approval` with
  both risk ratings (`impact` and `miss`).
- `merge`: the item is in **Review**, its PR is open, not a draft, CI is green,
  and the file's `review` has `must_fix` 0 for the PR's head commit. Only
  `merge.py`, on Tim's "merge #N" in the lead chat, answers it.
- `question`: the file's `questions` (from the last accepted report) isn't empty.
- `refusal`: the file has a `refusal` (a non-transient move.py or merge.py
  refusal), or `rejects` >= 2 (two report.py rejects in a row).
- `machine`: the file has an open `machine` entry, opened by lead with `open`.

`spec-approval` and `merge` count only in their stage; the rest in any stage.
Draft board items have no gates.

Usage:
    gates.py answer owner/repo#N KIND --said TEXT [--impact I --miss M]
    gates.py open owner/repo#N machine --text TEXT

Prints JSON. Exit codes: 0 recorded, 1 refused (nothing written), 2 bad item.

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

KINDS = ["spec-approval", "merge", "question", "refusal", "machine"]
IMPACT = ["low", "medium", "high", "critical"]
MISS = ["low", "medium", "high"]
REJECTS_GATE = 2
ITEM = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$")
MERGE_REFUSAL = "merge is answered only by merge.py, on Tim's 'merge #N' in the lead chat"

# Refusals lead retries on its own; alone they never make a refusal gate.
TRANSIENT = ("CI is still running", "GitHub is still checking")


class GateError(Exception):
    """A bad item reference."""


# --- working gates out --------------------------------------------------------

def approved(fields: dict) -> bool:
    approval = fields.get("approval")
    return (isinstance(approval, dict) and approval.get("impact") in IMPACT
            and approval.get("miss") in MISS)


def clean_review_of(fields: dict, head: str | None) -> bool:
    review = fields.get("review")
    if not (isinstance(review, dict) and head):
        return False
    commit = str(review.get("commit") or "").lower()
    return len(commit) >= 7 and head.lower().startswith(commit) and review.get("must_fix") == 0


def merge_ready(pr: dict | None) -> bool:
    return bool(pr) and pr.get("state") == "OPEN" and not pr.get("draft") and pr.get("ci") == "pass"


def item_gates(item: dict, fields: dict) -> list[dict]:
    ref = f"{item['repo']}#{item['number']}"
    out = []

    def add(kind: str, detail: str) -> None:
        out.append({"item": ref, "kind": kind, "detail": detail})

    stage, pr = item.get("stage"), item.get("pr")
    if stage == "Spec" and not approved(fields):
        add("spec-approval", "spec waits for approval with both risk ratings (impact and miss)")
    if stage == "Review" and merge_ready(pr) and clean_review_of(fields, pr.get("head")):
        add("merge", f"PR #{pr['number']} is green with a clean review of {pr['head'][:7]}")
    questions = [q for q in fields.get("questions") or [] if isinstance(q, str) and q.strip()]
    if questions:
        add("question", "; ".join(questions))
    refusal = fields.get("refusal")
    rejects = fields.get("rejects") or 0
    if isinstance(refusal, dict):
        add("refusal", f"{refusal.get('script')}.py refused: {'; '.join(refusal.get('reasons') or [])}")
    elif isinstance(rejects, int) and rejects >= REJECTS_GATE:
        add("refusal", f"report.py rejected {rejects} reports in a row")
    machine = [m for m in fields.get("machine") or [] if isinstance(m, dict)]
    if machine:
        add("machine", "; ".join(str(m.get("text")) for m in machine))
    return out


def compute(facts: dict, fields_by_item: dict) -> list:
    """Every open gate, in board order then kind order. Pure: reads nothing else."""
    gates = []
    for item in facts.get("items") or []:
        if item.get("kind") == "draft" or not item.get("repo"):
            continue
        fields = fields_by_item.get(f"{item['repo']}#{item['number']}") or {}
        gates += item_gates(item, fields)
    return gates


# --- refusals from move.py and merge.py ----------------------------------------

def is_transient(reason: str) -> bool:
    return reason.startswith(TRANSIENT)


def record_refusal(key: str, script: str, reasons: list[str]) -> None:
    """Record a refusal lead can't resolve; transient reasons alone set nothing."""
    if any(not is_transient(r) for r in reasons):
        state.update_item(key, refusal={"script": script, "at": state.now(), "reasons": reasons})


def clear_refusal(key: str) -> None:
    if state.read_item(key)["fields"].get("refusal"):
        state.update_item(key, refusal=None)


# --- answering and opening ------------------------------------------------------

def parse_ref(ref: str) -> tuple[str, int, str]:
    found = ITEM.match(ref or "")
    if not found:
        raise GateError(f"item must look like owner/repo#12, got {ref!r}")
    repo, number = found.group(1), int(found.group(2))
    return repo, number, state.item_id(repo, number)


def text_problems(text: str, name: str) -> list[str]:
    if not (text or "").strip():
        return [f"{name} is empty"]
    if state.secret_lines(text):
        return [f"{name} looks like it holds a secret; leave it out"]
    return []


def answer(ref: str, kind: str, said: str, impact: str | None = None, miss: str | None = None) -> dict:
    repo, number, key = parse_ref(ref)
    if kind == "merge":
        return refused(MERGE_REFUSAL)
    if kind not in KINDS:
        return refused(f"unknown gate kind {kind!r}; use one of {KINDS}")
    reasons = text_problems(said, "--said")
    if kind == "spec-approval":
        if impact not in IMPACT:
            reasons.append(f"spec-approval needs --impact, one of {IMPACT}")
        if miss not in MISS:
            reasons.append(f"spec-approval needs --miss, one of {MISS}")
    if reasons:
        return refused(*reasons)
    said = " ".join(said.split())
    changes = {
        "spec-approval": {"approval": {"said": said, "at": state.now(), "where": "lead",
                                       "impact": impact, "miss": miss}},
        "question": {"questions": []},
        "machine": {"machine": []},
        "refusal": {"refusal": None, "rejects": 0},
    }[kind]
    state.update_item(key, repo=repo, number=number, **changes)
    line = f"{kind} answered in lead: {said}"
    state.add_log(key, line)
    return {"outcome": "recorded", "item": ref, "kind": kind, "recorded": [line]}


def open_gate(ref: str, kind: str, text: str) -> dict:
    repo, number, key = parse_ref(ref)
    if kind != "machine":
        if kind in KINDS:
            return refused(f"{kind} gates are worked out from facts and item files, never opened by hand")
        return refused(f"unknown gate kind {kind!r}; only machine gates are opened")
    reasons = text_problems(text, "--text")
    if reasons:
        return refused(*reasons)
    text = " ".join(text.split())
    machine = list(state.read_item(key)["fields"].get("machine") or [])
    machine.append({"text": text, "at": state.now()})
    state.update_item(key, repo=repo, number=number, machine=machine)
    line = f"machine gate opened: {text}"
    state.add_log(key, line)
    return {"outcome": "recorded", "item": ref, "kind": kind, "recorded": [line]}


def refused(*reasons: str) -> dict:
    return {"outcome": "refused", "reasons": list(reasons)}


EXIT = {"recorded": 0, "refused": 1}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record Tim's answers to gates, or open a machine gate")
    sub = parser.add_subparsers(dest="command", required=True)
    ans = sub.add_parser("answer")
    ans.add_argument("item", help="owner/repo#12")
    ans.add_argument("kind", help=" | ".join(KINDS))
    ans.add_argument("--said", required=True, help="Tim's words")
    ans.add_argument("--impact")
    ans.add_argument("--miss")
    opener = sub.add_parser("open")
    opener.add_argument("item", help="owner/repo#12")
    opener.add_argument("kind", help="machine")
    opener.add_argument("--text", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "answer":
            result = answer(args.item, args.kind, args.said, args.impact, args.miss)
        else:
            result = open_gate(args.item, args.kind, args.text)
    except (GateError, state.StateError) as exc:
        print(f"gates: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return EXIT[result["outcome"]]


if __name__ == "__main__":
    sys.exit(main())
