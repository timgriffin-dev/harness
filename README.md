# harness

A personal harness for building software with AI, where **work only moves forward when its evals pass.**

Spec-driven tools tell an AI agent *what* to build. This harness also asks *did it build the right thing?* Every spec says "done when" as a table of evals, an agent loops until they pass, and the work board refuses to move an item on until CI agrees. An agent saying "done" is never proof.

**Status:** early. Built in the open while working through *Evals for AI Engineers* and using it on real projects.

## What will live here

- **Specs:** how work is described before an agent starts on it, with evals that must fail first.
- **lead:** one long-running session that hands each step to a fresh session, checks the step's report against GitHub, and moves the board only when evals are green. Commands: `brief`, `go`, `wrap`. Spec: [`specs/001-lead.md`](specs/001-lead.md).
- **Steps:** `spec`, `build` (loops until each phase's evals pass), `review`, `ship`. A person always merges.
- **Evals:** test cases, graders, and results that show whether the output is actually good.
- **Setup:** reusable instructions, skills, and hooks for AI coding agents (Claude Code first, other models welcome).

## Install

harness is a Claude Code plugin, and its repo is its own marketplace. In the repo that wants it:

```bash
claude plugin marketplace add timgriffin-dev/harness --scope project
claude plugin install harness@harness --scope project
```

Both commands need `--scope project`: the first records the harness marketplace in the repo's `.claude/settings.json` (`extraKnownMarketplaces`), the second enables the plugin there (`enabledPlugins`). Commit that file so a fresh clone is offered harness too; without the marketplace entry it has nowhere to install from. To have harness in every project instead, use `--scope user` on both.

You get:

- `/harness:evals [--only E1 E2] [--baseline]`: runs the current project's `evals/evals.toml` with harness's runner.
- `/harness:lead`: the lead skill (it also starts on "brief", "go #N" and "wrap").
- `/harness:spec owner/repo#N`, `/harness:build owner/repo#N`, `/harness:review owner/repo#N [recheck]`: the step skills lead's sessions run. Each holds its step's procedure, rules, how it counts evals, and the `lead-report` block it ends with.

**Updating.** The plugin has no version number: every commit on `main` is a new version. Turn on auto-update for the `harness` marketplace in `/plugin` (Marketplaces tab) to get each merge automatically, or update by hand:

```bash
claude plugin marketplace update harness
claude plugin update harness@harness --scope project
```

State (`~/.harness/`: config, item files, retros) lives outside the plugin, so updates never touch it. The git secret-scan hook is not part of the plugin; each repo keeps its own `.githooks/pre-commit`. CI has no Claude Code, so a repo's CI runs harness's runner from a checkout of harness instead.

## Specs

Every piece of work starts with a spec: copy [`specs/TEMPLATE.md`](specs/TEMPLATE.md) to `specs/NNN-name.md` in the project.

- **Goal, scope, out of scope:** what is being built and what isn't.
- **Progress:** how many phases are done, so a new session knows where to resume.
- **Risk:** two questions a person answers: how bad is it if this is wrong, and how likely are the evals to miss a mistake.
- **Done when:** a table of evals you can run. The work is done when they all pass.
- **Phases:** small steps, each tested on its own, so work can stop and resume.
- **Decisions and open questions:** what was chosen and why, and what is still undecided.

Two rules make the evals worth trusting:

1. **Every eval must fail before the work starts.** If it already passes, it isn't testing the change.
2. **A check must be able to fail.** A broken search also finds nothing, so a "nothing found" check also searches for something known to be there.

An agent should not start building until the spec is approved.

## Evals

A project lists its evals in `evals/evals.toml`, one `[[eval]]` per check:

```toml
[[eval]]
id = "E1"
checks = "Unit tests pass"   # shown in the report
run = "make test"            # shell command, run from the project root
timeout = 120                # seconds, optional
```

Run them with [`evals/run_evals.py`](evals/run_evals.py) (Python 3.11+, standard library only):

```bash
python3 path/to/harness/evals/run_evals.py [PROJECT_DIR] [--only E1 E2]
python3 path/to/harness/evals/run_evals.py --baseline   # before the work: every eval should fail
```

- Each eval runs in a **fresh temp copy** of the project, so evals can't change the project or each other. In a git repo the copy holds tracked and untracked files but not ignored ones (no stale build output).
- An eval **passes when its command exits 0** before its timeout. A timeout kills the command and anything it started.
- **Finding no evals is a failure**, never a pass.
- `--baseline` succeeds only when every eval fails, which checks rule 1 above.

harness runs its own tests this way: `python3 evals/run_evals.py`.

## Setup after cloning

```bash
git config core.hooksPath .githooks   # turn on the gitleaks secret scan before every commit
```

## Credits

Built on common patterns from the agent-harness and spec-driven development community (fresh sessions per step, state kept outside chats, checks that must be able to fail), shaped around evals.

## License

[MIT](LICENSE)
