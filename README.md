# harness

A personal harness for building software with AI: specs, loops, and evals.

Spec-driven tools tell an AI agent *what* to build. This harness also asks *did it build the right thing?*, with evals built into the loop instead of bolted on afterwards.

**Status:** early. Built in the open while working through *Evals for AI Engineers* and using it on real projects.

## What will live here

- **Specs:** how work is described before an agent starts on it.
- **Loops:** agent workflows, including gauntlet loops that run work through rounds of checks until it passes.
- **Evals:** test cases, graders, and results that show whether the output is actually good.
- **Setup:** reusable instructions, skills, and hooks for AI coding agents (Claude Code first, other models welcome).

## Setup after cloning

```bash
git config core.hooksPath .githooks   # turn on the gitleaks secret scan before every commit
```

## License

[MIT](LICENSE)
