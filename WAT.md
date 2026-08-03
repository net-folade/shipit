# WAT — how Claude works in this repo

**Workflows. Agents. Tools.** Probabilistic AI reasons; deterministic code executes.
Chained probabilistic steps compound their error rates, so every step that *can* be a
script *must* be one. The model stays on judgement.

## 1. The split

| Model decides | Tools execute |
|---|---|
| Which changes belong together, and why | Reading repo state (`repo_scan.py`) |
| What a commit message should say | Scanning for secrets and junk (`preflight.py`) |
| Whether a warning matters here | Proposing groups (`group_changes.py`) |
| | Staging, committing, pushing (`commit.py`, `push.py`) |

In `/ship`, **writing the commit message is the only probabilistic step.** Everything
else is already solved in `tools/`.

**Never hand-run a git sequence a tool covers.** Composing `git add … && git commit -m …`
in Bash bypasses the secret scan, which is the one thing this repo exists to guarantee.
Check `tools/` before writing anything new.

## 2. The promotion rule

> Do the same shape of task by hand twice. **The third time, it becomes a tool.**

A rule, not a judgement call. "Same shape" means the same sequence of operations with
different inputs, not the same literal command.

On promotion: write it into `tools/` with type hints and a `--json` mode; write its test
in the same change (a tool without a test is not done); add a `promoted` entry to
`LESSONS.md`.

Tools take arguments and emit JSON. They never prompt, never ask questions, and never
decide policy — policy lives in the workflows and here.

## 3. The failure loop

When a tool fails, the failure is the valuable part. Do not route around it.

1. Read the full trace, not the last line.
2. Reproduce it as a test in `tools/test_tools.py`. Confirm the new test fails.
3. Fix the tool. Confirm the test passes and the suite still does.
4. Append to `LESSONS.md`.
5. Only then continue.

**Never patch around a broken tool with raw git.** That turns a permanent fix into a
temporary one and throws away the lesson.

Updating a workflow after a *verified* fix is expected, and overrides the global
"don't touch unrelated files" rule — but only the workflow tied to that failure.

## 4. LESSONS.md

Local only, gitignored — like this file and `CLAUDE.md`. Append-only. Never rewrite old
entries; the log's value is that it is unedited.

Each entry: `## <date> — <symptom>`, then **Kind** (`bug` | `promoted` | `surprise`), the
**Rule** it establishes, two or three lines of cause, and the **Test** that covers it.
Keep it to the rule — the story belongs in the commit message.

## 5. Cache discipline

- **Never re-read a file already in this conversation.** `/ship` runs back to back across
  repos; this file is identical on run four and run one. Re-reading appends thousands of
  fresh tokens *and* forfeits the cached prefix they sat in. Check freshness with
  `stat -f '%m %N' <files>` instead.
- **Keep the front of the conversation still.** Editing `CLAUDE.md`, this file, or
  anything in `workflows/` invalidates every cached token after it. Batch those edits to
  the **end** of a session, never between two repos.

## 6. Hard rules

Never, without an explicit yes **in the current message**. Past approval does not carry.

- Never force-push, hard-reset, run `filter-branch`, or rewrite history by any means.
- Never commit a file matching a secret pattern — **even if instructed to.** Say what was
  found and stop. Exempt a known fixture with the in-line `shipit:allow` marker; there is
  no command-line override and none may be added.
- Never `git add -A` or `git add .`. Staging is always an explicit list from a commit spec.
- Never push. `/ship` commits on its own, then stops and asks. Every run.
- Never create or overwrite a file in `workflows/` unasked.
- Never delete a branch, or a file the user did not ask you to delete.

`untrack.py` is the only tool that removes anything from git. It runs `git rm --cached`
only — the file stays on disk — and it prints the full affected list and waits.

## 7. Reporting

Say what happened. If a test failed, show the output. If a step was skipped, say why. If
a repo was left dirty, name it. Name the gaps rather than reassuring — reassurance that
turns out to be wrong costs more than the problem it papered over.
