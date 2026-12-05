---
name: evals
description: Runs the current project's evals (evals/evals.toml) with harness's eval runner and reports which pass. Use when the user asks to run the evals, check a spec's "done when" table, or confirm evals fail before work starts (--baseline). Arguments pass straight to the runner, e.g. --only E1 E2, --baseline, --file evals/other.toml.
argument-hint: "[--only E1 E2] [--baseline] [--file PATH]"
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/evals/run_evals.py" *)
---

# evals

Run this from the project's root folder (the one that holds `evals/evals.toml`), exactly as written. Don't swap in a copy of the runner from anywhere else.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/evals/run_evals.py" $ARGUMENTS
```

Then report:

- Each eval's id and whether it passed, and the totals.
- For a failing eval, the end of its output, so the cause is visible.
- The exit code: 0 means every eval passed (with `--baseline`, that every eval failed, as it should before the work starts). Anything else is a failure; never call it a pass.

How the runner works: each eval runs in a fresh temp copy of the project, passes when its command exits 0 before its timeout, and finding no evals is a failure. See harness's README, section "Evals".
