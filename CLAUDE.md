# CLAUDE.md

## What this repo is

`harness` is Tim's **public** harness for building software with AI: specs, agent loops (including gauntlet loops), and evals. Think Spec Kit, but with evals as a first-class part of the loop: every spec should come with a way to check the result.

## Rules

- **This repo is public.** Never commit secrets, API keys, tokens, or `.env` files. A gitleaks pre-commit hook runs on every commit (`git config core.hooksPath .githooks`); never bypass it with `--no-verify`.
- **No private project details.** Don't copy in design docs, plans, or code from private repos (for example the game). Use generic examples instead.
- **Model-agnostic where it's cheap.** Claude is the primary model, but keep prompts, eval cases, and graders portable when that costs little.
- **Evals are not optional.** When adding a spec, loop, or prompt, add or update the evals that show whether it works.
- Commits here use the GitHub noreply email (set in this repo's local git config). Don't change it.
