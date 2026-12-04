# 001: lead, the session that runs the work

**Status:** in progress (approved 2026-12-04)
**Progress:** 6 of 6 phases built. E8 (a week of real use) is the last eval
**Risk** (set by a person, not the agent):
- How bad if it's wrong? medium (it moves the board and starts sessions, but never merges or pushes to `main`)
- How likely are the evals to miss a mistake? medium (the scripts are well covered; the skill's judgment is only checked by real use)

## Goal

One long-running chat, **lead**, hands out work to fresh sessions, checks what comes back, and keeps a GitHub Project board current. You make decisions; lead does the rest. Work only moves forward on the board when its evals pass, not when a session says it's done.

## Scope

- **Three commands:**
  - `brief`: one screen with what changed since you last looked, the decisions waiting on you (each with a recommendation), and what lead plans to start next.
  - `go #N`: start work on an item. Lead works out which step it's at and starts a session for it.
  - `wrap`: end of day. Saves where every item stands, writes a short retro, and files lessons as issues.
- **Board stages:** Idea → Spec → Build → Review → Done, as the board's Status field.
- **Work with no code** (a settings change) has no PR: it reaches Done only when a person closed its issue and it carries the `no-code` label.
- **Settings** in `~/.harness/config.json`: board owner and number, and where each repo is cloned.
- **Starting sessions:** lead starts each step as its own session, with a brief built from the issue and its spec. Where the platform can't start sessions, lead prints the brief to paste into a fresh chat instead.
- **Two levels only:** lead and the sessions it starts. Those sessions never start sessions of their own.
- **The report:** every step ends with a short, fixed-format report (item, step, result, PR, eval results). Lead checks the report against GitHub before it believes it.
- **The gate:** an item moves to Review or Done only when its PR exists and its CI evals are green.
- **Merging, on your word:** lead merges only when you tell it to in chat ("merge #N"), and only through a script that refuses unless the PR is open, not a draft, closes the item, has no conflicts and has green CI. After merging, the item moves to Done through the same gate.
- **Item files:** one small file per item in `~/.harness/items/`, outside every repo, so a fresh lead chat picks up where the last one stopped.
- **Scripts do the mechanics, the model does the judgment.** Reading GitHub, checking reports, writing item files and moving the board are scripts (Python standard library and the `gh` CLI). Choosing what's next and writing briefs are the model's job.

## Out of scope

- Full skills for the steps lead hands out (`spec`, `build`, `review`). The lead skill briefs each one; each gets its own spec after this one.
- Running anything without you: lead starts a session only after you say so in a reply to `brief` or with `go`.
- Merging on its own. Lead never merges unless you tell it to for that item.
- Lessons that come back at the right moment (memory). Later.

## Done when

| ID | Checks | Run | Passes when | Fails today? |
|----|--------|-----|-------------|--------------|
| E1 | Existing runner tests still pass | `python3 -m unittest discover -s tests` | exit 0 | no (guards against breaking it) |
| E2 | Facts script turns board, PR and CI data into one JSON summary per item | `python3 -m unittest tests/test_lead_facts.py` | exit 0 | yes |
| E3 | An empty or unreadable board is an error, never "nothing to do" (control: a board with items is read fine) | `python3 -m unittest tests/test_lead_facts.py -k empty` | exit 0 | yes |
| E4 | Report checker accepts a true report and rejects one whose PR doesn't exist or whose CI is red | `python3 -m unittest tests/test_lead_report.py` | exit 0 | yes |
| E5 | The board refuses to move an item to Review or Done while its evals are red | `python3 -m unittest tests/test_lead_move.py` | exit 0 | yes |
| E6 | Item files are written safely: a write that fails halfway leaves the old file intact | `python3 -m unittest tests/test_lead_state.py` | exit 0 | yes |
| E7 | The lead skill still states its commands and rules: removing any required line (the three commands, two levels only, merge only on your word, the eval gate) makes this test fail | `python3 -m unittest tests/test_lead_skill.py` | exit 0 | yes |
| E9 | The merge script refuses a PR with red, running or missing CI, a draft, a conflict, or one that doesn't close the item, and never calls merge when it refuses (control: a green, mergeable PR merges and its item moves to Done) | `python3 -m unittest tests/test_lead_merge.py` | exit 0 | yes |
| E10 | `brief.py` reports what changed since the last saved brief and what needs attention, from fresh facts, and saves only when asked (control: quiet items raise nothing) | `python3 -m unittest tests/test_lead_brief.py` | exit 0 | yes |
| E8 | Real use: a week of real work runs through lead without anyone hand-editing an item file or the board | Graded by Tim, from the item files and the board history | Tim says yes | yes |

E1 to E7, E9 and E10 run in CI on every pull request (issue #3, done).

## Phases

| # | What | Evals it moves to passing |
|---|------|---------------------------|
| 1 | Facts script: read the board, PRs and CI through `gh` into JSON | E2, E3 |
| 2 | Item files and safe writes | E6 |
| 3 | Report format and checker | E4 |
| 4 | Board moves, gated by evals | E5 |
| 4b | Merge on your word, gated by evals | E9 |
| 5 | The lead skill (`skills/lead/SKILL.md`): `brief`, `go`, `wrap`, starting sessions, handling reports; `brief.py`; the no-code path to Done; the prose check | E7, E10, then E8 over the following week |

## Decisions

| Decision | Choice | Why |
|----------|--------|-----|
| Name | `lead` | Short; says what it does without sounding like a chatbot |
| Commands | `brief`, `go`, `wrap` | You spend attention on decisions, not on asking for status |
| Work list | One GitHub Project board for all projects, using GitHub's built-in Repository field; a saved view per repo | `brief` needs to see everything competing for your attention in one place; GitHub boards take issues from many repos natively |
| What moves an item forward | Passing evals in CI, checked by a script | A session's own claim of "done" isn't proof |
| Where lead's state lives | `~/.harness/`, outside every repo | Works across all projects; private details never land in a public repo |
| Who merges | Lead, but only when you say "merge #N" in chat, through `merge.py` | You decided on 2026-12-04 that merging should be a script; the script's gate and your explicit word replace merging by hand. Protecting `main` (#4) makes GitHub enforce the CI part too |
| Shipping | A `build` ends with a pushed branch and an open PR with green CI; "ship" is lead merging on Tim's word | `report.py` already needs green CI for a done build, so a separate ship session would only repeat it |
| Work with no code | Done when a person closed the issue and it's labeled `no-code` | Settings changes have no PR to gate on; a person closing the issue with evidence is the check (found when protecting `main`, #4) |
| Report format | A fenced `lead-report` JSON block in the session's last message | Scripts parse it without guessing; one block per step |
| Scripts | Python standard library plus `gh` | Nothing to install, so "the check failed" never means "a package was missing" |

## Open questions

| Question | Blocking? | Lean | Confidence | Impact if wrong |
|----------|-----------|------|------------|-----------------|
| Should `~/.harness/` sync across machines (e.g. as a private repo)? | no | Not yet; one laptop for now | medium | Low: easy to turn into a repo later |
| May lead start the next step on its own when the previous one passes its evals? | no | Not in this spec; it asks in `brief` | high | Medium: decides how much it runs unattended |
