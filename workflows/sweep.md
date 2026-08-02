# Workflow — /sweep

A read-only health report across every repository under `~/Desktop/projects`. Zero input.
Nothing here writes to any repo.

## 1. Run it

```bash
python <shipit>/tools/sweep.py --json
```

One argument, optionally: a different root.

## 2. Report

Print the table as `sweep.py` renders it — do not rewrite it into prose. Then add a short
read the table cannot give on its own:

- **What to do next.** Usually one sentence naming the repo with the most work pending.
- **Anything structural.** A repo tracking a virtualenv, or several repos sharing the
  same wrong identity, is worth calling out as one problem rather than N rows.

## 3. Do not act

`/sweep` reports. It does not commit, untrack, switch branches, or push — even when the
fix is obvious.

If something needs fixing, name the command and stop:

```
flask_image_splitter tracks 1,892 .venv/ files.
  preview: python tools/untrack.py ~/Desktop/projects/flask_image_splitter --rule junk
```

Two cases that look like problems and usually are not — do not recommend a fix for
either unless asked:

- **A repo on a non-`main` branch.** `comfy-sits` sits on `demo-pages`, which is how its
  GitHub Pages deploy works. Report it; do not offer to switch it.
- **Uncommitted work in progress.** Dirty is a normal state, not a defect.
