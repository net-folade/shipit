# Workflow — /ship

Turn a dirty repository into a clean set of atomic commits, then stop and ask before
pushing.

**Autonomy contract.** Steps 1–5 run with no input. Step 6 always stops. A `block`
finding in step 2 stops everything before anything is staged.

Target repo is the current working directory unless an argument names another.

---

## 1. Preflight

```bash
python <shipit>/tools/preflight.py <repo> --json
```

Read the JSON. Do not run `git status` yourself — everything you need is in the report,
and re-deriving it burns tokens for a worse answer.

## 2. Act on severity

**Any `block` finding → stop here.** Print the file and line, say what was detected, and
end the run. Do not stage. Do not commit. Do not offer to commit anyway — there is no
override, per WAT.md §6. The only thing to say is what was found and where.

**`warn` findings → report, then continue.** They are not gates. Print each one plainly
before the commits, so they are read rather than buried underneath.

Two warnings deserve a specific sentence rather than a raw dump:

- `tracked:junk-or-private` — say how many files and name the fix:
  `python <shipit>/tools/untrack.py <repo> --rule junk` to preview.
- `identity:name` / `identity:email` — say it splits the contribution graph on GitHub.

**`info` → mention only if relevant.**

If `state.dirty_count` is 0, say "nothing to commit" and stop. That is a complete answer.

## 3. Group

```bash
python <shipit>/tools/group_changes.py <repo> --json
```

This is a *proposal*, mechanically derived from directories and file kinds. Your job is
the part it cannot do:

- **Merge** groups that are one logical change. A new endpoint and its test are usually
  one commit, not two — unless the test is large enough to stand alone.
- **Split** a group that does two unrelated things, even in one directory.
- **Reorder** only if a commit would otherwise describe something not yet added.
- **Drop** nothing. Every non-junk changed file must appear in exactly one group; a file
  in no group silently stays uncommitted, which is the failure mode this replaces.

## 4. Write the messages

This is the only genuinely probabilistic step in the workflow. Everything else is a tool.

- Conventional commits, **one line, no body.** `feat(api): add lead ranking endpoint`
- Imperative mood: "add", not "added" or "adds".
- Scope is the module or directory when it clarifies; omit it when it does not.
- ≤72 characters — `commit.py` refuses longer, so check before calling it.
- Say what changed, not what file changed. `fix(auth): reject expired tokens` beats
  `fix: update auth.py`.
- No "scaffold", no filler, no Claude attribution, no trailers.

Types available: `feat fix docs style refactor perf test build ci chore`.

## 5. Commit

Build the spec and pass it on stdin:

```bash
echo '[{"files":["a.py"],"message":"feat: ..."}]' \
  | python <shipit>/tools/commit.py <repo> --spec -
```

`commit.py` re-runs the block check before staging, so a secret that appeared between
steps 1 and 5 still stops the run. If it exits 2, read the reason and fix the spec —
do not work around it with raw git.

## 6. Stop

Print what was committed, then ask. Exactly this shape:

```
committed to <branch>

  a1b2c3d4  feat(api): add lead ranking endpoint      2 files
  e5f6g7h8  test(api): cover ranking edge cases       1 file

  2 warnings — 1,892 tracked files match ".venv/"; run untrack.py to fix

push to origin/<branch>?
```

**Do not push.** Not as a follow-up, not because the last run was approved, not because
it seems obviously fine. Wait for a yes in the current message. Then:

```bash
python <shipit>/tools/push.py <repo> --json
```

Check `verified` in the result. If it is `false`, the push reported success but the
remote ref does not match local HEAD — say so; do not retry, and never add `--force`.

---

## When something fails

Follow WAT.md §3: read the trace, reproduce it as a test, fix the tool, log it in
LESSONS.md. Do not fall back to running git by hand — that bypasses the secret scan,
which is the one thing this workflow exists to guarantee.
