# harness

A personal harness for building software with AI: specs, loops, and evals.

Spec-driven tools tell an AI agent *what* to build. This harness also asks *did it build the right thing?*, with evals built into the loop instead of bolted on afterwards.

**Status:** early. Built in the open while working through *Evals for AI Engineers* and using it on real projects.

## What will live here

- **Specs:** how work is described before an agent starts on it.
- **Loops:** agent workflows, including gauntlet loops that run work through rounds of checks until it passes.
- **Evals:** test cases, graders, and results that show whether the output is actually good.
- **Setup:** reusable instructions, skills, and hooks for AI coding agents (Claude Code first, other models welcome).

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

## Setup after cloning

```bash
git config core.hooksPath .githooks   # turn on the gitleaks secret scan before every commit
```

## License

[MIT](LICENSE)
