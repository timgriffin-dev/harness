# NNN: Title

**Status:** draft | approved | in progress | done
**Progress:** 0 of N phases done (a bookmark, so a new session resumes at the next phase)
**Risk** (set by a person, not the agent):
- How bad if it's wrong? low | medium | high | critical
- How likely are the evals to miss a mistake? low | medium | high

## Goal

One or two sentences: what changes, and why it matters.

## Scope

- What this spec delivers.

## Out of scope

- What it deliberately leaves for later (name the later spec if there is one).

## Done when

The spec is done when every eval below passes. Each eval is something you can run, not an opinion.

| ID | Checks | Run | Passes when | Fails today? |
|----|--------|-----|-------------|--------------|
| E1 | What it checks | `command to run` | Exit code 0, or a stated threshold | yes |

Rules for evals:

- **Show each eval failing before the work starts.** An eval that already passes proves nothing. Record the result in the last column.
- **A "nothing found" check needs a control.** A broken search also finds nothing, so run the same search for something you know is there. If that isn't found, the check is broken.
- If a check can only be judged by a person or a model, say who grades it and against what rubric.

## Phases

Small steps, each one done and tested on its own, so work can stop and resume between them.

| # | What | Evals it moves to passing |
|---|------|---------------------------|
| 1 | First step | E1 |

## Decisions

| Decision | Choice | Why |
|----------|--------|-----|

## Open questions

| Question | Blocking? | Lean | Confidence | Impact if wrong |
|----------|-----------|------|------------|-----------------|
