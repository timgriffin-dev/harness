# 006: Gates: brief.py lists Tim's gates; only those reach him

**Status:** approved (Tim, 2026-12-05, in the spec session: "approved, medium and medium, lean yes on both")
**Progress:** 5 of 5 phases done (E10, real use, still to come)
**Risk** (set by a person, not the agent). Set by Tim, 2026-12-05:
- How bad if it's wrong? **medium**. Nothing here merges or writes to GitHub, and a missed `merge` gate only delays a merge. But a wrongly closed `spec-approval` gate lets lead start a build Tim never approved, and a dropped `refusal` or `machine` gate stalls an item silently.
- How likely are the evals to miss a mistake? **medium**. Working out gates is pure code over facts and item files, covered by unit tests with controls. Whether lead puts only gates to Tim, phrased the agreed way, and whether step sessions record answers honestly, is only checked by real use (E10).

Covers timgriffin-dev/harness#20. Closes the loop spec 004 left open ("Handing over to #20").

## Goal

Harness gets two interfaces (Tim, 2026-12-04): scripts print JSON for agents, and Tim sees only **gates**, each with lead's recommendation. Today lead decides from memory what to put to Tim, and the brief mixes gates with routine work. This spec makes `brief.py` work out the `gates` list from the facts and lead's item files, records each answer where the next brief can see it (including answers Tim gives inside a step session), and makes the lead skill pass Tim only those.

## Scope

### The five gates

| Kind | Open when (worked out by `gates.py`) | Closed when |
|---|---|---|
| `spec-approval` | The board item is in **Spec** and its item file has no `approval` with both risk ratings | An `approval` with `impact` and `miss` is recorded (lead chat, or a step session's report) |
| `merge` | Stage **Review**, PR open, not a draft, CI `pass`, and the item file's `review` has `must_fix` 0 for the PR's current head commit | The PR is merged (facts), or anything above stops being true. Only `merge.py`, on Tim's "merge #N" in the lead chat, answers it |
| `question` | The item file's `questions` (from the last accepted report) is not empty | A later accepted report replaces them, or an answer is recorded |
| `refusal` | The item file has a `refusal` (a non-transient `move.py` or `merge.py` refusal), or `rejects` ≥ 2 (two `report.py` rejects in a row) | The same script later succeeds for the item, an accepted report resets `rejects`, or Tim's answer is recorded |
| `machine` | The item file has an open `machine` entry, opened by lead with `gates.py open` | Tim's answer is recorded |

`spec-approval` and `merge` are tied to their stages and skip items in other stages; `question`, `refusal` and `machine` count in any stage. Draft board items (no repo) have no gates. Order: board order, then the kind order above.

### `lead/gates.py` (new)

Same style as the other lead scripts: standard library, writes only through `state.py`, JSON on stdout, exit codes 0 / 1 / 2.

- **`compute(facts, fields_by_item) -> list`** is a pure function: `facts` is `facts.py`'s output, `fields_by_item` maps `owner/repo#N` to that item file's fields. Each gate is `{"item": "owner/repo#N", "kind": "<kind>", "detail": "<one line of facts>"}`. `detail` is built from fixed wording plus facts (PR number, short commit, a question's text, a refusal's reasons); never Tim's or lead's prose.
- **`gates.py answer owner/repo#N KIND --said TEXT [--impact I --miss M]`** records Tim's answer, in his words, in the item file and logs one line `<kind> answered in lead: <said>`.
  - `spec-approval` needs `--impact` (low | medium | high | critical) and `--miss` (low | medium | high); it sets `approval = {"said", "at", "where": "lead", "impact", "miss"}`.
  - `question` clears `questions`; `machine` clears `machine`; `refusal` clears `refusal` and `rejects`.
  - `merge` is refused (exit 1): "merge is answered only by merge.py, on Tim's 'merge #N' in the lead chat".
- **`gates.py open owner/repo#N machine --text TEXT`** adds `{"text", "at"}` to the item's `machine` list and logs it. The other four kinds are refused (exit 1): they are worked out, never opened by hand.
- Refusals (exit 1, `{"outcome": "refused", "reasons": [...]}`, nothing written): an unknown kind, `merge`, opening a computed kind, a missing or bad rating, empty text, or text that looks like a secret (`state.secret_lines`; the reason gives no text). A bad item reference exits 2.

### Item file fields (`state.py`)

`FIELDS` gains `approval`, `questions`, `review`, `refusal`, `rejects` and `machine`. Written only by `gates.py`, `report.py --record`, `move.py` and `merge.py`.

### `report.py check --record`

- Without `--record`, `report.py` writes nothing, as today.
- With `--record`, after checking, it writes the verdict to the item file: `last_report` (as the skill does by hand today), `rejects` (+1 on a reject, 0 on an accept, unchanged on a wait), and on **accept** only: `questions` from the report (replacing the old ones), `review = {"commit", "must_fix", "nits"}` for a review with findings, and each entry of the report's `answered`. It prints the check's JSON plus `"recorded": [<one line per change>]`, so lead can tell Tim in one line when an answer came from a step session.
- New optional report field **`answered`**: answers Tim gave in that step session, `[{"kind": "spec-approval" | "question" | "machine", "said": "<Tim's words>", "at": "<date>", "impact": ..., "miss": ...}]` (`impact` and `miss` for `spec-approval` only, and required there).
- A report whose `answered` holds a `merge` or `refusal` kind is **rejected**: "a merge is answered only in the lead chat with 'merge #N'; a relayed or in-session approval is never a merge answer". A malformed entry is a parse error (exit 2), and a `said` that looks like a secret is rejected without echoing it.
- An answer from a report is recorded with `"where": "<step> session"`, and logged `<kind> answered in <step> session: <said>`.

### `move.py` and `merge.py` record refusals

- A refusal with at least one non-transient reason sets `refusal = {"script": "move" | "merge", "at", "reasons": [...]}`. Transient reasons alone (CI still running; GitHub still checking mergeability) set nothing: lead retries those itself. Both cases are still logged as today.
- A successful move or merge of the item clears `refusal`.
- `add.py` refusals aren't gates: they happen before an item file exists, and lead tells Tim at once.

### `facts.py` and `brief.py`

- `facts.py` adds `head` (the PR's `headRefOid`) to each PR. It's a field of the `gh pr list` call it already makes, so no new call.
- `brief.py`'s JSON gains `"gates": [...]` after `attention`, from `gates.compute(facts, <item files of board items>)`. Item files are local; **`brief.py` makes exactly the `gh` calls it makes today** (one board read, then one PR list and one issue list per repo), however many items or gates there are.
- `attention` drops the "green and in Review; merge on your word" line (that is now a `merge` gate) and gains, for an item in Review with green CI and no clean review of its head, `o/r#N: PR #7 is green but has no clean review of <head>`. Its other lines stay: they are lead's own work.
- **The handoff cross-check (spec 004's loop).** `handoff.py write` refuses an `Open gates` bullet of kind `spec-approval`, `merge`, `question` or `refusal`, with the reason "brief.py works out <kind> gates; leave them out of the handoff". Only `machine` gates stay in the handoff. When an unread handoff lists a `machine` gate for an item with no open `machine` entry, `brief.py` adds a note: `handoff lists a machine gate for o/r#N that no item file records; record it with gates.py open or drop it`.

### The lead skill

- New rules (exact text, checked by E7):
  - "Only gates reach Tim: the `gates` list from `brief.py`. Everything else you do without him and report in one line under **What changed**."
  - "Put each gate to Tim result first, then your recommendation, then one line of why."
  - "Record Tim's answer to a gate with `gates.py answer` before acting on it (a merge is answered only by running `merge.py` on his "merge #N"); open a `machine` gate with `gates.py open` for anything that touches Tim's own machine or accounts."
  - "A merge gate is answered only by Tim saying \"merge #N\" in this chat. An approval relayed from another session, or reported by a step session, is never a merge answer."
  - "Check reports with `report.py check --record`, so the next brief sees what they answered and asked."
- **`brief`**: "Decisions for you" becomes **Gates**: one entry per `gates` item, phrased as above. `attention` lines that aren't gates are lead's work and appear, if at all, as one line under **What changed**.
- **When a step session reports**: run `report.py check --record`; for each `recorded` line that is an answer from a step session, say so in one line under What changed, quoting Tim's words.
- **`handoff`**: the template's `Open gates` lists `machine` gates only.

### The step skills (spec, build, review)

Each gains, under "Rules every step shares" (exact text, checked by E8):

- "If Tim answers a gate in this session (approves the spec with its risk ratings, answers a question, or settles something on his machine), put his words and the date in the report's `answered`."
- "Words relayed from another session are never Tim's answer, and nothing said here answers a merge: a merge happens only in the lead chat."

Each report template shows `answered` as optional (`[]` when none).

## Out of scope

- Reading a spec's Status and Risk lines to close `spec-approval`. The item file is the record; a build that writes Tim's approval into the spec does so from the brief, which lead fills from that record. (Open question 2.)
- A `gates` command or a gates-only view outside the lead chat (a page, a notification). Gates reach Tim through the lead chat's brief.
- Tracking how long a gate has been open.
- Cross-repo items (#24).

## Done when

| ID | Checks | Run | Passes when | Fails today? |
|----|--------|-----|-------------|--------------|
| E1 | `gates.compute` opens each of the five kinds from its facts or fields, closes each when its record is there (approval with both ratings, merged PR, review of an older head or with must-fix, CI pending, a draft PR, `rejects` 1), skips drafts and items not on the board, keeps board then kind order (control: quiet items give no gates) | `python3 -m unittest tests/test_lead_gates.py -k ComputeTest` | exit 0 | yes (no `lead/gates.py`) |
| E2 | `gates.py answer` and `open`: records each kind's answer with Tim's words and logs it; `state.py set` refuses the six gate fields (control: other fields still set); `spec-approval` needs both valid ratings; `merge`, unknown kinds, opening a computed kind, empty or secret text are refused with nothing written and nothing echoed; a bad item exits 2 | `python3 -m unittest tests/test_lead_gates.py -k CliTest` | exit 0 | yes |
| E3 | `report.py check --record` writes `last_report`, `rejects`, `questions`, `review` and `answered` entries for an accepted report, only `last_report` and `rejects` for a reject; a plain `check` writes nothing; `answered` with `merge` or `refusal` is rejected; a bad `answered` entry exits 2; a secret `said` is rejected and appears nowhere in the output | `python3 -m unittest tests/test_lead_report.py -k RecordTest` | exit 0 | yes |
| E4 | `move.py` and `merge.py` record a non-transient refusal, not a transient-only one (CI running, mergeability being checked), and clear it on a later success | `python3 -m unittest tests/test_lead_gates.py -k RefusalRecordTest` | exit 0 | yes |
| E5 | `brief.py` JSON has `gates` after `attention`, from facts and item files; answering a gate drops it on the next run; `attention` no longer has the merge line but flags green-without-clean-review; facts PRs carry `head`; the `gh` calls are the same list as today's for a board of 1 item and of 30 items with gates on all of them (API budget) | `python3 -m unittest tests/test_lead_brief.py -k GatesTest` | exit 0 | yes |
| E6 | `handoff.py write` refuses `spec-approval`, `merge`, `question` and `refusal` gates with the fixed reason and accepts `machine` ones (control); `brief.py` notes a handoff machine gate with no open record, and not one that has it (control) | `python3 -m unittest tests/test_lead_handoff.py tests/test_lead_brief.py -k HandoffGatesTest` | exit 0 | yes |
| E7 | The lead skill states the five new rules, plus Tim's two rules added during the build (lanes, archiving; #29) (removing any line fails, by the existing ablation test) | `python3 -m unittest tests/test_lead_skill.py` | exit 0 | yes |
| E8 | Each step skill states the two answer rules, and its report template, filled, still passes `report.py` with an `answered` list | `python3 -m unittest tests/test_step_skills.py -k AnsweredRulesTest` | exit 0 | yes |
| E9 | All of harness's evals pass, so nothing else broke | `python3 evals/run_evals.py` | exit 0 | yes (E1 to E8 fail) |
| E10 | Real use: a day of lead where Tim sees only gates, each result first with a recommendation and one line of why; an approval Tim gives in a step session drops out of the next brief; no merge happens without "merge #N" in the lead chat | Graded by Tim, against that day's briefs | Tim says yes | yes (no `gates` list exists) |

E1 to E8 are unit tests with temp `$HARNESS_HOME` folders and a fake `gh`, like the other lead tests; none touches the real `~/.harness/`. E10 runs after the build and isn't counted in the spec report.

**Existing tests this spec changes on purpose.** The build updates them in the same phase as the change, and says so in the commit:
- `tests/test_lead_brief.py` `AttentionTest.test_green_pr_in_review_waits_for_a_merge_word` (the line becomes a `merge` gate), and the `GOOD_HANDOFF`/`HANDOFF` fixtures (their `merge` gate becomes a `machine` one).
- `tests/test_lead_handoff.py`'s `GOOD` draft and the refusal cases built from it: its `merge` and `spec-approval` gates become `machine` gates. Every refusal case keeps testing what it tests today.

### Baseline

Run 2026-12-05 on this branch (from `origin/main` at e371156) before any code, with `python3 evals/run_evals.py --baseline` and each eval's own command:

- E1 `ComputeTest`: 18 of 18 fail, "lead/gates.py doesn't exist yet".
- E2 `CliTest`: 9 of 9 fail, the same.
- E3 `RecordTest`: 11 tests, 16 errors with subtests, all `SystemExit: 2` (`report.py check` has no `--record`).
- E4 `RefusalRecordTest`: 6 of 6 fail, "lead/gates.py doesn't exist yet" (no refusal is recorded either).
- E5 `GatesTest`: 5 of 6 fail (`'gates' not found`, `KeyError: 'gates'`, `KeyError: 'head'`); the 1-item budget test passes (guard, below).
- E6 `HandoffGatesTest`: 4 handoff subtests fail (each computed kind is accepted), brief's note test fails (no note), and brief's control errors (`unknown field(s): machine`, no such item field yet). The handoff's control passes (guard).
- E7 `test_lead_skill.py`: 27 failures: the five new lines are missing, so the ablation test fails for every rule.
- E8 `AnsweredRulesTest`: 12 failures (both lines missing from all three skills; no template has `answered`, and `report.py` rejects it as an unknown field).
- E9: `run_evals.py --baseline` reports `runner-tests` failing (329 tests, 78 failures and 21 errors, all in the classes above); E2, E3 and E4 of spec 002 still pass. Every test that existed before this spec still passes.

Guards already passing, not counted: E5's `test_budget_one_item` (today's call list, which must not change) and E6's `test_control_machine_gates_are_written` in `test_lead_handoff.py` (the handoff already accepts a `machine` gate and must keep doing so). Both sit inside evals that fail as a whole.

## Phases

| # | What | Evals it moves to passing |
|---|------|---------------------------|
| 1 | `state.py` fields; `lead/gates.py` (`compute`, `answer`, `open`) | E1, E2 |
| 2 | `report.py check --record` and the `answered` field | E3 |
| 3 | `move.py` and `merge.py` record and clear `refusal` | E4 |
| 4 | `facts.py` `head`; `brief.py` `gates`, the `attention` change, the handoff note; `handoff.py` refuses computed gate kinds; update the fixtures named above | E5, E6 |
| 5 | Lead skill and step skills | E7, E8, then E9; E10 in real use |

## Decisions

| Decision | Choice | Why |
|----------|--------|-----|
| Where gates come from | `gates.compute` over `facts.py`'s output and item files, never the chat | #20: "from facts and state, not from memory"; survives compaction and new leads |
| API budget | No new `gh` calls in `brief.py`; `head` rides on the existing PR list call; item files are local | `brief.py` hit the GraphQL rate limit on 2026-12-05. E5 checks the call list for 1 and 30 items |
| Merge gate needs a clean review of the head | Yes: green and in Review isn't enough | Lead asks "merge #N?" only after a review with no must-fix; a push after the review needs a new one. `head` makes this checkable from facts |
| Who answers a merge | Only `merge.py`, on Tim's "merge #N" in the lead chat. `gates.py` and reports can't | Today's lesson: a step session merged on "push it live", and a relayed approval is not Tim's word in the lead chat |
| Answers given in a step session | The session puts Tim's words in its report's `answered`; `report.py --record` writes them to the item file on accept, and lead tells Tim in one line | Today's lesson: Tim answers risk ratings in step sessions; the gate should drop out without asking him again, and he sees that it did |
| Transient refusals | Not gates: lead retries when CI finishes or GitHub has checked mergeability | Only a refusal "lead can't resolve" reaches Tim (#20) |
| Report rejects | A gate after two rejects in a row; one reject goes back to the session | Lead resolves a first reject by sending it back; a second means it needs Tim |
| `add.py` refusals | Not gates; lead tells Tim straight away | No item file exists yet, and the answer is needed before anything else happens |
| Machine gates | Opened by lead with `gates.py open`, stored in the item file; the handoff keeps carrying them, cross-checked by `brief.py` | GitHub can't see them, so a script can't work them out; spec 004 keeps them in the handoff |
| Computed kinds in the handoff | `handoff.py` refuses them | Spec 004's handover: what facts can show drops out, so two leads never disagree with the board |
| How a gate is phrased | Result first, recommendation, one line why: a skill rule, not code | Tim, 2026-12-04. Lead writes the words; `detail` gives it the facts |
| Gate `detail` text | Fixed wording plus facts; question text and refusal reasons are the only quoted text | Keeps the JSON small and predictable for agents; Tim's words stay in the item log |
| Spec Status line and `spec-approval` | Not read: the item file's `approval` is the only record | Build took the spec session's lean (open question 2), per lead's brief, 2026-12-05 |
| Report rejects before a gate | Two in a row (`rejects` >= 2) | Build took the spec session's lean (open question 3), per lead's brief, 2026-12-05 |
| `rejects` on a `wait` verdict | Left as it is: a reject adds one, an accept resets it to 0, a wait (CI still running) changes nothing | A wait is neither a reject nor an accept; resetting on it would hide a stuck item that alternates reject and wait |
| Lanes (Tim's rule, added during the build, #29) | At most one active item per lane, one lane per repo in config (so Tim's two lanes, portfolio-site and harness, follow from his config); an item is active while in Spec, Build or Review, including while it waits on a gate; lead checks the lane is free before starting a step and queues the rest | Tim, 2026-12-05, via lead. Checked by E7's skill-text test |
| Archiving step sessions (Tim's rule, added during the build, #29) | After each step's work is handed on, lead archives the finished step session unasked: the spec session once its build starts, the build session once its PR merges (kept while review fixes may go back to it); review subagents need none | Tim, 2026-12-05, via lead. Checked by E7's skill-text test |

## Open questions

Tim answered on 2026-12-05: a spec approval given in a step session closes the gate, and lead quotes his words once under What changed (the first question below). The other two are non-blocking and the build takes their lean.

| Question | Blocking? | Lean | Confidence | Impact if wrong |
|----------|-----------|------|------------|-----------------|
| Should a `spec-approval` answered in a step session (from the report's `answered`) close the gate without Tim seeing it again? | No | Yes, and lead quotes his words once under What changed | Medium | A session that misreports Tim's approval starts a build he didn't approve. The one-line quote is the check; making lead re-ask would undo today's lesson |
| Should `brief.py` also read a spec's Status line to close `spec-approval`? | No | No: the item file is the one record | Medium | If Tim approves by editing the spec himself, the gate stays open until lead records it with `gates.py answer`; one extra line, no harm |
| Refusal after two report rejects, or after one? | No | Two | Medium | One: Tim sees every reject, including ones a session fixes in minutes. Three: a stuck item waits longer |
