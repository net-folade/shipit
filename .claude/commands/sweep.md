---
description: Read-only git health report, scoped to where you run it
---

Read `workflows/sweep.md` and follow it.

Target: $ARGUMENTS — a repo, a folder of repos, or `--all` for the whole fleet.
With no argument the current directory decides: inside a repo it reports that repo,
otherwise every repo in the folder.

This command is read-only. Report what you find and name the fix — do not apply it.
