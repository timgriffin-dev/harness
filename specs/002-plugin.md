# 002: harness as a Claude Code plugin

**Status:** draft
**Progress:** 0 of 5 phases built
**Risk** (set by a person, not the agent; proposed below, Tim to confirm):
- How bad if it's wrong? medium (every repo that uses harness, and lead itself, would load skills and scripts from the plugin; a bad release reaches all of them on update)
- How likely are the evals to miss a mistake? low to medium (install and update are checked end to end with the real `claude` CLI; whether Claude picks the skills up in a real session is only checked by real use)

## Goal

Other repos install harness once, as a Claude Code plugin, instead of copying files or pointing at a clone in a fixed place. A fix pushed to harness reaches them with `claude plugin update`. The first one to do it is `timgriffin-dev/portfolio-site`, which runs its own evals through the plugin (issue #2).

## Scope

- **The harness repo is both the plugin and its marketplace.** `.claude-plugin/plugin.json` describes the plugin `harness`; `.claude-plugin/marketplace.json` lists that one plugin with source `./`. Installing is two commands, in the repo that wants it:
  ```bash
  claude plugin marketplace add timgriffin-dev/harness
  claude plugin install harness@harness --scope project
  ```
- **No `version` in the manifests.** The commit SHA is then the version, so every commit on `main` is an update and nobody has to remember to bump a number. (Checked: a local marketplace without a version installs as the SHA, and a new commit updates it.)
- **What the plugin ships:**
  - Skills: `lead` (becomes `/harness:lead`) and a new `evals` skill (`/harness:evals [--only E1 E2] [--baseline]`) that runs the current project's `evals/evals.toml` with the plugin's own runner.
  - The `lead/` scripts and `evals/run_evals.py`, used from the plugin's install folder.
  - No Claude Code hooks yet; the plugin layout leaves room for `hooks/hooks.json` when the gauntlet or step skills need one.
- **No fixed paths.** The lead skill today says scripts live in `~/code/harness/lead/`. Everything the plugin ships reaches its own files as `${CLAUDE_PLUGIN_ROOT}/...`, which Claude Code fills in for skills, commands and hooks. (Checked: a plugin skill's `${CLAUDE_PLUGIN_ROOT}` and `${CLAUDE_SKILL_DIR}` are filled in before the model sees them.) The scripts already find each other relative to their own file, so they need no change.
- **State stays where it is.** `~/.harness/` (config, item files, retros) is outside the plugin, so updates never touch it.
- **portfolio-site switches over:** installs the plugin at project scope, commits `.claude/settings.json` so a fresh clone is offered the plugin, and runs its evals with `/harness:evals`. Its notes stop pointing at a harness clone.
- **Tim's own lead switches over:** the `~/.claude/skills/lead` symlink into the clone is replaced by the plugin installed at user scope.
- **README:** an "Install" section with the two commands above and how to update.

## Out of scope

- **CI in other repos.** CI has no Claude Code, so a repo's CI keeps running harness's runner from a checkout of harness (as harness's own CI does). portfolio-site has no CI yet.
- **The git secret-scan hook.** Each repo keeps its own `.githooks/pre-commit`. It must work for plain `git commit` with no Claude involved, and the plugin's install folder changes with every version, so `core.hooksPath` can't point into it.
- **Publishing to the public plugin directory.** harness is its own marketplace; no icon, no submission.
- **The step skills** (`spec`, `build`, `review`: #5, #6, #7). They will ship in this plugin, using the same `${CLAUDE_PLUGIN_ROOT}` rule, each under its own spec.
- **Other agents than Claude Code.** The scripts and runner stay plain Python with no Claude dependency, so another agent can still run them from a clone.

## Done when

| ID | Checks | Run | Passes when | Fails today? |
|----|--------|-----|-------------|--------------|
| E1 | Existing unit tests still pass | `python3 -m unittest discover -s tests` | exit 0 | no (guards against breaking it) |
| E2 | harness is a plugin named `harness`, listed by its own marketplace with source `./`, no `version`, MIT license; ships the `lead` and `evals` skills (controls: a manifest with a version, a wrong name or a wrong source is caught) | `python3 -m unittest discover -s tests/plugin -p test_plugin_manifest.py` | exit 0 | yes: no manifests, no `evals` skill |
| E3 | No shipped file (skills, commands, agents, hooks, `lead/`, `evals/`) names a fixed clone path; every `${CLAUDE_PLUGIN_ROOT}/...` path in them exists; the lead skill runs its scripts that way (controls: a planted `~/code/harness` path and a made-up `${CLAUDE_PLUGIN_ROOT}` path are caught) | `python3 -m unittest discover -s tests/plugin -p test_plugin_paths.py` | exit 0 | yes: the lead skill names `~/code/harness` |
| E4 | `/harness:evals`, with the plugin copied to a cache-like folder, runs a second repo's evals from that repo and passes its arguments through (control: the second repo's failing eval makes it fail) | `python3 -m unittest discover -s tests/plugin -p test_plugin_evals_skill.py` | exit 0 | yes: no `evals` skill |
| E5 | Claude Code's own validator accepts both manifests (errors fail; the no-version warning is expected) | `test -f .claude-plugin/plugin.json && claude plugin validate .claude-plugin/marketplace.json && claude plugin validate .` | exit 0 | yes: no manifests |
| E6 | In a sandbox (own `CLAUDE_CONFIG_DIR`, no login, no model calls): a second repo adds this checkout as a marketplace, installs `harness@harness` at project scope, its settings enable it, the installed copy in the plugin cache has the skills, scripts and runner, and that runner passes the repo's passing eval (control: fails its failing eval) | `python3 evals/plugin/install_check.py` | exit 0 | yes: the marketplace can't be added |
| E7 | In the same kind of sandbox: a new commit to harness reaches the installed repo on `claude plugin update`, and the new copy has the change (control: updating with no new commit keeps the version) | `python3 evals/plugin/update_check.py` | exit 0 | yes: the marketplace can't be added |
| E8 | Real use, portfolio-site: installed from GitHub at project scope with `.claude/settings.json` committed; in a fresh session there, `/harness:evals --only E24` runs E24 through the plugin and it passes; nothing in the repo points at a harness clone any more | Graded by Tim, from that session and the portfolio-site PR | Tim says yes | yes: not installed |
| E9 | Real use, lead: the `~/.claude/skills/lead` symlink is gone, harness is installed at user scope, and a fresh lead chat's `brief` runs `brief.py` from the plugin's install folder | Graded by Tim, from that chat | Tim says yes | yes: lead runs from the symlinked clone |

E2 to E7 live in [`evals/plugin.toml`](../evals/plugin.toml): `python3 evals/run_evals.py --file evals/plugin.toml`. Their tests are in `tests/plugin/`, which E1's discovery doesn't reach, so harness's CI stays green while they fail. Phase 3 moves E2 to E4 into `evals/evals.toml` so CI runs them on every pull request. E5 to E7 need the `claude` CLI, which CI doesn't have, so they run locally before a PR.

Every eval failing first was checked on 2026-12-04: `python3 evals/run_evals.py --file evals/plugin.toml --baseline` reports E2 to E7 all failing. To check the evals can pass, a throwaway prototype (manifests, an `evals` skill, one changed line in the lead skill), built in a scratch folder and not committed, passed all six.

## Phases

| # | What | Evals it moves to passing |
|---|------|---------------------------|
| 1 | Manifests: `.claude-plugin/plugin.json` and `marketplace.json`; README "Install" section | E5 (E2 waits for the `evals` skill) |
| 2 | Skills: the `evals` skill; the lead skill reaches its scripts as `${CLAUDE_PLUGIN_ROOT}/lead/...` | E2, E3, E4 |
| 3 | Install and update, end to end, in the sandbox; fix whatever the real install shows (files the cache leaves out, say). Move E2 to E4 into `evals/evals.toml`. PR, merged on Tim's word | E6, E7 |
| 4 | portfolio-site installs from GitHub (needs phase 3 on `main`), commits `.claude/settings.json`, drops pointers to a harness clone. Its own PR in portfolio-site | E8 |
| 5 | Tim's lead moves to the plugin: remove the symlink, install at user scope, run `brief` | E9 |

## Decisions

| Decision | Choice | Why |
|----------|--------|-----|
| Where the marketplace lives | In the harness repo itself, source `./` | One repo to push to; `marketplace add timgriffin-dev/harness` is easy to remember. A separate marketplace repo would only matter with several plugins |
| Versioning | No `version` field; the commit SHA is the version | Every merge is a release, so a fix can't be stuck behind a forgotten bump. The validator warns about it; that warning is expected |
| How skills find scripts | `${CLAUDE_PLUGIN_ROOT}/...` in skill text | Filled in by Claude Code (checked), works wherever the cache puts the plugin. The scripts already import each other relative to their own file |
| How a repo runs its evals | A `/harness:evals` skill wrapping `run_evals.py` | One name in every repo instead of a path to a clone; arguments pass straight through |
| Install scope in a project | `--scope project`, with `.claude/settings.json` committed | The repo records that it uses harness, so a fresh clone or a new session gets it without setup |
| Git secret-scan hook | Stays a file in each repo | It must run for plain `git commit`, and the plugin folder moves on every update |
| Install and update evals | Real `claude plugin` commands in a sandbox with its own `CLAUDE_CONFIG_DIR` | Tests the real thing without touching Tim's settings; installing from a local marketplace needs no login or model calls (checked) |
| Where E2 to E7 live until built | `evals/plugin.toml`, tests in `tests/plugin/` | Failing evals on a spec branch shouldn't turn harness's own CI red; phase 3 moves the CI-safe ones in |

## Open questions

| Question | Blocking? | Lean | Confidence | Impact if wrong |
|----------|-----------|------|------------|-----------------|
| Phases 4 and 5 change things outside this repo: a PR in portfolio-site, and Tim's own `~/.claude` setup (remove the `lead` symlink, install at user scope). Who does them: the build session, or Tim? | yes, for phases 4 and 5 | The build session opens the portfolio-site PR (on a branch, merged on Tim's word); Tim does phase 5 himself, since it changes his own setup | medium | Low: either way the evals are the same |
| Should updates be automatic (turn on auto-update for the harness marketplace) or run by hand with `claude plugin update harness@harness`? | no | Automatic for Tim's machine, since every merge to `main` has passed CI; revisit when someone else uses it | medium | Medium: a bad merge reaches every repo at its next start instead of when Tim chooses |
| Rename the skill to keep `/lead`, or accept `/harness:lead`? | no | Accept `/harness:lead`; lead triggers on "brief", "go #N" and "wrap" anyway | high | Low: only the slash name changes |
