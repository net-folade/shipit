# Workflow — /sweep

A read-only health report. Zero input. Nothing here writes to any repo.

## 1. Run it

```bash
uv run --no-dev --project <shipit> <shipit>/tools/sweep.py [target] --json
```

Scope follows where you are, so the same command means the useful thing in both places:

| Invocation | Reports |
|---|---|
| `/sweep` inside a repo (or any subdirectory of one) | that repo |
| `/sweep` in a folder of repos | all of them |
| `/sweep <name-or-path>` | that repo, or that folder's repos |
| `/sweep --all` | the whole fleet, from anywhere |

## 2. Report

Print the table as `sweep.py` renders it — do not rewrite it into prose. Then add the
read the table cannot give:

- **What to do next**, usually one sentence naming the repo with the most pending work.
- **Anything structural** — several repos sharing one wrong identity is one problem, not
  N rows.

For a single-repo sweep, skip the table if it is one line and just say the state.

## 3. Do not act

`/sweep` reports. It does not commit, untrack, switch branches, or push — even when the
fix is obvious. Name the command and stop:

```
flask_image_splitter tracks 1,892 .venv/ files.
  preview: uv run --no-dev --project <shipit> <shipit>/tools/untrack.py <path> --rule junk
```

Two things that look like problems and usually are not — do not offer a fix unless asked:

- **A repo on a non-`main` branch.** `comfy-sits` sits on `demo-pages`, which is how its
  GitHub Pages deploy works.
- **Uncommitted work.** Dirty is a normal state, not a defect.
