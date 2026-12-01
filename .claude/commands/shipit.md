---
description: Scan, group, and commit the current repo — then stop before pushing
---

Read `workflows/ship.md` in full and follow it exactly.
In that file, `<shipit>` means the root of this repository.

Target repository: $ARGUMENTS (default: the current working directory).

Two things that are never negotiable, restated here because they are the whole point:

1. A `block` finding stops the run. No override exists.
2. Never push without a yes in the current message.
