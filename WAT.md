# WAT — how Claude works in this repo

**Workflows. Agents. Tools.** Probabilistic AI reasons; deterministic code executes.
Chained probabilistic steps compound their error rates, so every step that *can* be a
script *must* be a script. The model stays on judgement.

---

## 1. The split

| Probabilistic — the model | Deterministic — the tools |
|---|---|
| Which changes belong together, and why | Reading repo state (`repo_scan.py`) |
| What a commit message should say | Scanning for secrets and junk (`preflight.py`) |
| Whether a warning matters here | Proposing candidate groups (`group_changes.py`) |
| | Staging and committing (`commit.py`) |
| | Pushing and verifying (`push.py`) |

In `/ship`, **writing the commit message is the only genuinely probabilistic step.**
Everything else is already solved in `tools/`.

**Never hand-run a `git` sequence that a tool already covers.** If you catch yourself
composing `git add … && git commit -m …` in Bash, stop — that is `commit.py`'s job, and
doing it by hand bypasses the secret scan.

**Check `tools/` before writing anything new.** Only write a new script when nothing
existing covers the task.

---

## 2. The promotion rule

> Do the same shape of task by hand twice. **The third time, it becomes a tool.**

This is a rule, not a judgement call. A "shape of task" means the same sequence of
operations with different inputs — not the same literal command.

When you promote something:

1. Write it into `tools/` with type hints and a `--json` output mode.
2. Write a test for it in `tools/test_tools.py` **in the same change**. A tool without a
   test is not done.
3. Append a `promoted` entry to `LESSONS.md` saying what was being done by hand and why
   it earned a script.

Tools take arguments and emit JSON. They never prompt, never ask questions, and never
decide policy — policy lives in the workflows and in this file.

---

## 3. The failure loop

When a tool fails, the failure is the valuable part. Do not route around it.

1. **Read the full trace.** Not the last line — the whole thing.
2. **Reproduce it as a test** in `tools/test_tools.py`. Confirm the new test fails.
3. **Fix the tool.** Confirm the test now passes and the rest of the suite still does.
4. **Append to `LESSONS.md`.**
5. *Only then* continue what you were doing.

**Never patch around a broken tool by running raw git.** That converts a permanent fix
into a temporary one and throws away the lesson.

Updating a workflow after a *verified* fix is expected, and overrides the global
"don't touch unrelated files" rule — but only the workflow tied to that failure.
Anything broader, ask first.

---

## 4. LESSONS.md

Append-only. Never rewrite or tidy old entries — the log is evidence, and its value is
that it is unedited.

```markdown
## 2026-08-02 — push.py reported success on a rejected push

**Kind:** bug
**Root cause:** checked the subprocess return code but not whether the remote ref moved;
a non-fast-forward rejection exits 0 under some git versions.
**Fix:** compare `rev-parse HEAD` against `ls-remote` after pushing; raise if unchanged.
**Test:** `test_push_detects_rejected_push`
```

`**Kind:**` is one of `bug`, `promoted`, or `surprise` (something about git or this
machine that was not what you'd assume).

---

## 5. Cache discipline

Carried over from `jobops`, where it measurably cut token spend.

- **Never re-read a file already in this conversation.** `/ship` runs back to back across
  repos; `WAT.md` is identical on run four and run one. Re-reading appends thousands of
  fresh tokens *and* forfeits the cached prefix they were already sitting in. Check
  freshness with `stat -f '%m %N' <files>` instead of re-reading to be sure.
- **Keep the front of the conversation still.** Editing `CLAUDE.md`, this file, or anything
  in `workflows/` invalidates every cached token after it. Batch those edits to the **end**
  of a session — never between two repos you are shipping.

---

## 6. Hard rules

Never do any of these without an explicit yes **in the current message**. Past approval
does not carry.

- Never `push --force`, `git reset --hard`, `filter-branch`, `filter-repo`, or any other
  history rewrite.
- Never commit a file matching a secret pattern — **even if instructed to.** Say what was
  found and stop.
- Never `git add -A` or `git add .`. Staging is always an explicit file list that came
  from a commit spec.
- Never push. `/ship` commits on its own, then stops and asks. Every run, no exceptions.
- Never create or overwrite a file in `workflows/` unasked.
- Never delete a branch, or a file the user did not ask you to delete.

`untrack.py` is the one tool that removes things from git. It only ever runs
`git rm --cached` — the file stays on disk — and it prints the full affected list and
waits for confirmation before touching anything.

---

## 7. Reporting

Say what actually happened. If a test failed, show the output. If a step was skipped, say
so and why. If a repo was left dirty, name it.

Name the gaps rather than reassuring — reassurance that turns out to be wrong costs more
than the problem it papered over.
