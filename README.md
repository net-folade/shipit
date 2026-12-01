# shipit

A deterministic git shipping skill.

## Usage

```
/shipit          # scan, group, commit — then stop and ask before pushing
/sweep           # health report; scope depends on where you run it
/sweep <repo>    # just that repo
/sweep --all     # the whole fleet, from anywhere
```

Tools also run standalone:

```bash
uv run --no-dev tools/preflight.py <repo> --json      # secrets, junk, identity, branch
uv run --no-dev tools/untrack.py <repo> --rule junk   # preview; --apply to execute
```

## Rules

- **Nothing is pushed without a yes.**
- **A suspected secret stops everything**, before staging.
- **No `git add -A`.** Staging is an explicit file list from a commit spec.
- **No history rewrites** of any kind.
- **`untrack.py` never deletes.** It runs `git rm --cached`; files stay on disk.

## Setup

Python 3.11+, no runtime dependencies; `pytest` and `ruff` for development.

Before first use, set your own name and email under `[identity]` in `config/patterns.toml`
— preflight warns when a repo's git identity doesn't match.

```bash
uv run pytest tools/test_tools.py -q    # no network, no real repos touched
```
