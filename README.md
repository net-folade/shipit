# shipit

A deterministic git shipping pipeline, built on the WAT framework: markdown workflows
describe the process, Claude Code orchestrates, Python scripts do the deterministic work.

Two commands. `/ship` turns a dirty repo into atomic commits; `/sweep` reports on every
repo you own.

## Usage

```
/ship                # scan, group, commit, then stop and ask before pushing
/sweep               # read-only health report across ~/Desktop/projects
```

`/ship` commits without asking and **pushes only with a yes**. Local commits are
reversible; a push is public. A suspected secret hard-stops the run before anything is
staged, and there is no override.

The tools also run standalone:

```bash
python tools/preflight.py <repo> --json      # secrets, junk, identity, branch
python tools/sweep.py --json                 # fleet report
python tools/untrack.py <repo> --rule junk   # preview; --apply to execute
```

## Why

Mining 420 prompts of shell history, git ceremony was 19% of everything typed — and it
was the same prompt retyped each time, carrying the same standing preferences ("one-line
messages", "atomic", "gitignore it first"). Every commit was a multi-turn conversation
re-establishing rules that should already hold.

The care wasn't working either. A first-run audit found a committed virtualenv
(1,892 files), agent-instruction files tracked in two repos, `.DS_Store` in three, and
three different git identities splitting one contribution graph.

## Layout

```
WAT.md              # how the agent works here — read first
LESSONS.md          # append-only failure log
workflows/          # the SOPs: ship.md, sweep.md
.claude/commands/   # thin slash-command entry points
tools/              # python — the deterministic half
config/patterns.toml
```

## Rules

- **Nothing is pushed without a yes.** Every run stops before the remote.
- **A suspected secret stops everything**, before staging. No flag overrides it.
- **No `git add -A`.** Staging is always an explicit file list from a commit spec.
- **No history rewrites**, ever — no force push, no reset --hard, no filter-branch.
- **`untrack.py` never deletes.** It runs `git rm --cached`; files stay on disk.

## Learning

`WAT.md` sets two rules that matter more than the code: the same task done by hand twice
becomes a tool the third time, and every tool failure gets reproduced as a test before
it gets fixed. `LESSONS.md` is the record — six entries so far, five of them bugs this
repo found in itself, including a secret-allowlist hole that would have let a real
credential through.

## Setup

Python 3.11+ (for `tomllib`). No runtime dependencies. `pytest` and `ruff` for development.

```bash
python -m pytest tools/test_tools.py -q     # 70 tests, no network, no real repos touched
```
