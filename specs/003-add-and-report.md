# 003: add.py puts issues on the board; report.py knows what a done spec looks like

**Status:** approved (Tim, 2026-12-04)
**Progress:** 3 of 3 phases done
**Risk** (set by a person, not the agent):
- How bad if it's wrong? **Low** (Tim): lead scripts only, and `add.py` checks everything before it writes.
- How likely are the evals to miss a mistake? **Medium** (Tim): the tests use a fake `gh`; the first real add of portfolio-site #10–#15 is the real check.

Covers timgriffin-dev/harness#17 and #18.

## Goal

Two gaps stop lead from running its own loop. Lead may change the board only through scripts, and no script adds an issue to it, so new issues never reach `brief` (#17). And `report.py` rejects a correct spec report, because it reads "done with failing evals" as a contradiction, when for a spec every eval failing first is the point (#18). This spec closes both.

## Scope

- **`lead/add.py owner/repo#N`** adds an existing, open issue to the board in **Idea**:
  - Owner and board number come from `$HARNESS_HOME/config.json` (default `~/.harness/`), the same file `brief.py` reads. No `--owner`/`--project` flags.
  - The issue's repo must be a key of the config's `repos`, compared case-insensitively (`Owner/Repo` in config matches `owner/repo`). Any other repo is refused. The item file and the board match use the repo name as GitHub spells it (from the issue's URL).
  - A closed issue is refused: there is nothing left to do on it.
  - A pull request is refused (`gh issue view` answers for PRs too), and so is an issue whose URL names another repo than the one typed (a transferred issue), so the config check can't be bypassed. Both added in review of PR #19, shown failing first.
  - Already on the board: no change, whatever stage it is in (add never moves an item back to Idea). One exception: an item on the board with **no** stage (an earlier add that stopped halfway) gets Idea.
  - Adding means `gh project item-add`, then setting Status to Idea with `gh project item-edit`, the same way `move.py` sets a stage.
  - The item file (via `state.py`) gets `repo`, `number`, `title`, `stage: "Idea"` and one log line saying it was added.
  - Same style as `move.py`: standard library, an injectable `gh`, prints JSON `{"outcome": "added" | "unchanged" | "refused", "stage": ..., "reasons": [...]}`.
  - Exit codes: 0 added or already there, 1 refused, 2 error (no or bad config, bad item reference, issue not found, board unreadable or only partly read, board without an Idea option).
  - It checks everything it can before it writes: a refusal or an error never calls `item-add` or `item-edit`, and a refusal never creates an item file.
- **`report.py check` is step-aware about evals:**
  - A **spec** with result `done` is accepted only when `failed > 0` and `passed == 0` (every eval shown failing first) and its branch exists on GitHub (already checked today).
  - A spec report counts only the evals that must fail first. A regression guard that already passes is marked as a guard in the spec's "Done when" table (its "Fails today?" cell says `no (guard)`) and named in the report's summary; it is not counted in `evals`, so it doesn't block `passed == 0`. The report format doesn't change.
  - A done spec with any passing eval, or with no evals at all, is rejected, and the reason says so.
  - **build, review and ship** keep today's rule: done means no failing evals (plus green CI on the PR).
  - `blocked` and `needs-decision` reports are unchanged for every step.
- **The lead skill** says new issues reach the board only through `add.py`, and that a spec report counts only failing-first evals, with guards listed separately.

## Out of scope

- Creating issues. `add.py` adds an issue that already exists; Tim (or a session, with Tim's OK) files it first.
- Draft items on the board. Only issues.
- Adding pull requests to the board.
- Removing items from the board.
- Bulk adds (`add.py` takes one item; lead runs it once per issue).

## Done when

| ID | Checks | Run | Passes when | Fails today? |
|----|--------|-----|-------------|--------------|
| E1 | `add.py` adds an open issue from a configured repo: one `item-add` with the issue's URL, then Status set to Idea; the item file holds repo, number, title, stage Idea and an "added" log line; owner and board come from config | `python3 -m unittest tests/test_lead_add.py -k AddTest` | exit 0 | yes (no `lead/add.py`) |
| E2 | Adding an item already on the board changes nothing in any stage, and calls neither `item-add` nor `item-edit`; an item on the board with no stage gets Idea without a second `item-add` (control: E1, the same issue not on the board, is added) | `python3 -m unittest tests/test_lead_add.py -k NoOpTest` | exit 0 | yes |
| E3 | A repo missing from config, a closed issue, a pull request, or an issue that now lives in another repo is refused: no board writes and no item file (control: the same issue in a configured repo is added) | `python3 -m unittest tests/test_lead_add.py -k RefuseTest` | exit 0 | yes |
| E4 | Errors exit 2 and write nothing: no config, a config without owner/project, a bad item reference, an issue that doesn't exist, a partly read board, a board with no Idea option. CLI exit codes are 0 / 1 / 2 | `python3 -m unittest tests/test_lead_add.py -k ErrorTest -k CliTest` | exit 0 | yes |
| E5 | A done spec report with `passed == 0`, `failed > 0` and a pushed branch is accepted (the report for #2 that was rejected); a done spec with any passing eval, or no evals, is rejected and says why; failing-first with an unpushed branch is still rejected (control: the same counts on a done build are still rejected) | `python3 -m unittest tests/test_lead_report.py -k SpecStepTest` | exit 0 | yes |
| E6 | The lead skill states that new issues reach the board only through `add.py`, and that a spec report counts only failing-first evals (removing either line fails the check, by the existing ablation test) | `python3 -m unittest tests/test_lead_skill.py` | exit 0 | yes |
| E7 | All of harness's evals pass, so nothing else broke | `python3 evals/run_evals.py` | exit 0 | yes (E1 to E6 and E8 fail) |
| E8 | Repo names compare to config case-insensitively: `o/r#12` with `O/R` in config is added, recorded under GitHub's spelling, and an item already on the board under another case is unchanged (control: `x/y` is still refused) | `python3 -m unittest tests/test_lead_add.py -k CaseTest` | exit 0 | yes |

Baseline, run 2026-12-04 on this branch before any code: every eval fails (exit 1).
E1 5 failures, E2 3, E3 3, E4 9 (all with "lead/add.py doesn't exist yet"); E5 4 (the #2-style report is rejected for its failing evals; passing or missing evals are accepted); E6 10 (the new skill line is missing); E7 `run_evals.py` reports 0 of 1 passed, 35 test failures.

Added after Tim's answers (2026-12-04, still before any code): E8, and the second required skill line in E6. Both shown failing first (E8: 4 failures with "lead/add.py doesn't exist yet"; E6: 12 failures, both new lines missing).

Before building, E7 fails only because of the new tests; every test that existed before this spec still passes, except `test_spec_step_needs_its_branch_to_exist`, whose spec report now shows its evals failing first (the old version encoded the rule #18 removes).

These are unit tests with a fake `gh`, like the other lead tests. They prove the scripts call `gh` the way this spec says; they don't prove `gh project item-add` behaves as its help says. The first real `add.py` run (one of portfolio-site #10–#15) is the check on that; lead runs `brief.py` after it and the item must show in Idea.

## Phases

| # | What | Evals it moves to passing |
|---|------|---------------------------|
| 1 | `report.py`: step-aware eval rule for spec | E5 |
| 2 | `lead/add.py`, with config loading shared with `brief.py` (move `load_config` into `state.py` or a small shared module; `brief.py` keeps its behavior) | E1, E2, E3, E4 |
| 3 | Skill line: new issues reach the board only through `add.py`; `brief`/`go` mention it where an issue isn't on the board yet | E6, then E7 |

Phase 1 first: it is small, and it lets lead accept this spec's own report and the one for #2.

## Decisions

| Decision | Choice | Why |
|----------|--------|-----|
| One spec for #17 and #18 | Yes | Tim approved it; both unblock lead and are small |
| Where add.py gets owner and board | Config only | Lead runs one board; flags would be one more thing to get wrong. Also what the brief asked for |
| Already on the board | No-op, any stage | Adding must never move work backwards; moving is `move.py`'s job |
| On the board with no stage | Set Idea | Repairs an add that stopped between `item-add` and `item-edit`, so re-running add is always safe |
| Closed issues | Refused | Nothing to do on them; a closed issue in Idea would be noise in `brief` |
| Refusals logged in an item file? | No | A refused issue isn't lead's item; an item file for it would show up in `state.py list`. The refusal reasons go to stdout |
| Order of checks | Config, repo, issue, board, Idea option, then write | A refusal or error leaves nothing half done |
| Spec done rule | `passed == 0 and failed > 0` | Exactly what #18 asks. An eval that already passes proves nothing (TEMPLATE.md) |
| Empty board | Fine for add (unlike `facts.py`) | Adding the first item to an empty board is legitimate; a partly read board is still an error |
| Passing regression guards in a spec | Not counted in the report's `evals`; marked `no (guard)` in the table and named in the summary | Tim, 2026-12-04. Keeps `passed == 0` strict without losing guards, and the report format stays as it is |
| Repo name case | Compare to config case-insensitively; record GitHub's spelling | Tim, 2026-12-04. GitHub names are case-insensitive |

## Open questions

None. Tim answered both on 2026-12-04 (see Decisions).
