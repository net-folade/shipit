# Workflow — /shipit

Turn a dirty repository into atomic commits, then stop and ask before pushing.

Steps 1–5 run with no input, except the branch question in step 2. Step 6 always stops
and asks; step 7 asks only when it applies. A `block` in step 2 ends the run before
anything is staged. Target is the current directory unless an argument names another.

## 1. Preflight

```bash
uv run --no-dev --project <shipit> <shipit>/tools/preflight.py <repo> --json
```

Read the JSON. Do not run `git status` yourself — everything is in the report, and
re-deriving it costs tokens for a worse answer.

## 2. Act on severity

**Any `block` → stop.** Print the file and line, say what was detected, end the run. Do
not stage, do not offer to commit anyway. If it is a known test fixture, the fix is a
`shipit:allow` marker on that line, not a flag.

**`warn` → report, then continue.** Not gates. Print them before the commits so they get
read. Two deserve a sentence rather than a raw dump:

- `tracked:junk-or-private` — say how many files, and name
  `uv run --no-dev --project <shipit> <shipit>/tools/untrack.py <repo> --rule junk` to preview.
- `identity:*` — say it splits the contribution graph on GitHub.

If `state.dirty_count` is 0, say "nothing to commit" and stop. That is a complete answer.

**`branch:default` → stop and ask, before anything is committed.** The commits would go
straight to the default branch, and moving them off later means rewriting history.
Ask:

```
on <branch> — commit here, or create a feature branch first? (here / <branch-name>)
```

On a branch name, run `git -C <repo> switch -c <branch-name>` — uncommitted changes
come along — and continue. On "here", continue as is.

## 3. Group

```bash
uv run --no-dev --project <shipit> <shipit>/tools/group_changes.py <repo> --json
```

A mechanical proposal from directories and file kinds. Your job is what it cannot do:

- **Merge** groups that are one logical change — a new endpoint and its test are usually
  one commit.
- **Split** a group doing two unrelated things, even in one directory.
- **Reorder** only if a commit would otherwise describe something not yet added.
- **Drop nothing.** Every non-junk changed file lands in exactly one group; a file in no
  group silently stays uncommitted, which is the failure this replaces.

## 4. Write the messages

The only probabilistic step here. Everything else is a tool.

- Conventional commits, **one line, no body**: `feat(api): add lead ranking endpoint`
- Imperative: "add", not "added" or "adds".
- Scope when it clarifies; omit when it does not.
- ≤72 chars — `commit.py` refuses longer.
- Say what changed, not which file. `fix(auth): reject expired tokens` beats
  `fix: update auth.py`.
- No filler, no attribution, no trailers.

Types: `feat fix docs style refactor perf test build ci chore`.

## 5. Commit

```bash
echo '[{"files":["a.py"],"message":"feat: ..."}]' \
  | uv run --no-dev --project <shipit> <shipit>/tools/commit.py <repo> --spec -
```

`commit.py` re-runs the block check before staging. Exit 2 means read the reason and fix
the spec — never work around it with raw git.

## 6. Stop

Print what was committed, then ask:

```
committed to <branch>

  a1b2c3d4  feat(api): add lead ranking endpoint      2 files
  e5f6g7h8  test(api): cover ranking edge cases       1 file

  2 warnings — 1,892 tracked files match ".venv/"; untrack.py to fix

push to origin/<branch>?
```

**Do not push.** Not as a follow-up, not because the last run was approved. Wait for a
yes in the current message, then:

```bash
uv run --no-dev --project <shipit> <shipit>/tools/push.py <repo> --json
```

If `verified` is `false`, the push reported success but the remote ref does not match
local HEAD — say so, do not retry, never force.

## 7. Offer a pull request

Only after a push with `verified: true`, and only when the commits are not on a default
branch: preflight raised no `branch:default`, or step 2 switched to a feature branch.
Ask:

```
open a pull request for <branch>?
```

Wait for a yes in the current message, then:

```bash
cd <repo> && gh pr create --fill
```

Print the PR URL. If gh says a PR already exists for the branch, print that URL instead
of creating another. Never merge.
