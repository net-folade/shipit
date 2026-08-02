# Lessons

Append-only. Newest at the bottom. Format and rules are in `WAT.md` §4.

Each entry: `## <date> — <symptom>`, then **Kind** (`bug` | `promoted` | `surprise`),
**Root cause**, **Fix**, **Test**.

---

## 2026-08-02 — `git rev-list @{u}..HEAD` hung indefinitely during the initial audit

**Kind:** surprise

**Root cause:** not isolated. Run across ~20 repos, the audit stalled with no output and
had to be killed twice, at the 2- and 3-minute marks. Both runs died on
`flask_image_splitter` — the repo with 1,892 tracked `.venv/` files and the only SSH
remote — but a later run touched that same repo with `ls-files` and `remote -v` and
returned instantly, so neither the file count nor the remote is confirmed as the cause.

Recording it as unresolved on purpose. The honest lesson is not "SSH hangs"; it is that
a git call can block indefinitely for reasons not worth chasing, so no git call may ever
be made without a timeout.

**Fix:** every git call in `tools/` goes through one helper that sets
`GIT_TERMINAL_PROMPT=0`, `GIT_SSH_COMMAND='ssh -o BatchMode=yes'`, and a hard
`subprocess` timeout. A timeout is a normal result, reported as such — never a hang.

**Test:** `test_git_call_times_out_cleanly`

---

## 2026-08-02 — an audit wrongly reported 59 commits co-authored by Claude

**Kind:** surprise

**Root cause:** the check grepped commit bodies for `claude`, which matched the harmless
`Claude-Session: https://claude.ai/code/...` trailer the CLI appends. Real attribution
would appear as a `Co-Authored-By:` trailer or in the author field. Every commit across
all repos is in fact authored by Folade — there was no attribution problem at all.

Worth recording because Folade deleted an entire GitHub repo over Claude attribution,
so a false positive here is expensive: it invites a destructive fix to a non-problem.

**Fix:** `preflight.py` checks the author field and `Co-Authored-By:` trailers
specifically, and explicitly ignores `Claude-Session:` lines.

**Test:** `test_session_trailer_is_not_attribution`

---

## 2026-08-02 — `patterns.toml` failed to parse on first load

**Kind:** surprise

**Root cause:** TOML *literal* strings (single-quoted) support no escaping at all, so a
regex containing a `'` — as the character class `["'=:\s]` does — terminates the string
early. Literal strings were chosen precisely to avoid escaping backslashes in regexes,
and that choice is what broke on quotes.

**Fix:** any pattern containing a single quote uses a multi-line literal (`'''…'''`),
which tolerates lone quotes. Two patterns needed it: `aws-secret-access-key` and
`generic-assignment`.

**Test:** `test_every_secret_pattern_compiles` — loads the real config and compiles every
pattern, so a future badly-quoted regex fails the suite rather than `/ship`.


---

## 2026-08-02 — the secret allowlist would have let a real key through

**Kind:** bug

**Root cause:** `secret_allowlist.values` was one flat list matched as a *substring*
against the captured value, and it contained generic words — `test`, `none`, `example`,
`null`. So any real credential containing one of those anywhere inside it was silently
allowlisted. `sk_live_TESTa1b2c3...` would have been waved straight through the check
whose entire job is to stop it.

Found by two failing tests, not by reading the code. The tests failed for what looked
like a boring reason (the fixture's fake AWS key was 21 chars, one too long to match the
regex) and the allowlist hole was underneath it.

**Fix:** split into `exact` — must equal the whole captured value — and `contains`,
which now holds only unambiguous placeholder markers (`your-api-key`, `xxxxxxxx`,
`changeme`). Generic words moved to `exact`.

**Test:** `test_generic_word_inside_a_real_key_is_not_allowlisted`, plus
`test_aws_key_must_be_exactly_twenty_chars` for the regex boundary that masked it.

---

## 2026-08-02 — commit specs would have staged directory stubs, not files

**Kind:** bug

**Root cause:** `repo_scan` ran `git status --untracked-files=normal`, and `normal`
collapses a wholly-untracked directory into one entry — `app/` rather than
`app/main.py`. Everything downstream inherited that: `classify('app/')` sees an empty
basename and falls through to `other`, so a new source directory was mis-bucketed, and
the commit spec built from it would have named a directory where a file belonged.

Surfaced by `test_grouping_separates_source_docs_and_tests` expecting a `source` group
and getting `other`. The grouping assertion caught a scanning bug two layers below it.

**Fix:** `--untracked-files=all`. Slower on a repo with a large untracked tree, which is
acceptable — those files are exactly what needs to be seen, and every git call is
timeout-bounded anyway.

**Test:** `test_grouping_separates_source_docs_and_tests`, plus
`test_scan_lists_untracked_files_individually`.

---

## 2026-08-02 — `/sweep` timed out on the repo that tracks a virtualenv

**Kind:** bug

**Root cause:** the previous entry's fix — `--untracked-files=all` — is 200× slower than
the default on a pathological repo. Measured on `flask_image_splitter`, which tracks
1,892 `.venv/` files across 42 MB: `-uall` takes **6.1s**, `-unormal` takes **0.03s**,
because `-uall` stats every tracked file rather than stopping at the directory. Run
concurrently across 19 repos on 8 workers, that overran the 15s budget and the repo came
back `timed out: status`.

This also finally isolates the mystery hang in entry one, which was recorded as
unresolved: it is this repo, and it is the untracked-file walk. The timeout did exactly
what it was built to do — one slow repo was reported as slow and the other 18 finished.

The two fixes are in genuine tension: `/ship` needs `-uall` for correct file paths,
`/sweep` needs `-unormal` for speed. Neither is right everywhere.

**Fix:** `scan()` takes an `untracked` parameter. `/ship` passes `all` because its output
feeds a commit spec; `/sweep` passes `normal` because it only counts. Untracking the
virtualenv in phase 6 removes the cost at its source.

**Test:** `test_scan_untracked_mode_is_selectable`

---

## 2026-08-02 — a private-path rule would have broken a published README

**Kind:** surprise

**Root cause:** `private.paths` was seeded from `jobops` conventions, where
`deliverables/` holds local-only output. That rule is global, so it fired on
`demo-control-tower` — where `deliverables/screenshots/*.png` is embedded in the README
and renders on the GitHub page. Untracking those six files would have replaced five
screenshots with broken image links.

Caught because Folade asked whether other repos had tracked junk, which widened the scan
from three repos to nineteen and exposed the rule firing somewhere it should not.

The general lesson: a path rule lifted from one project's layout is a guess about every
other project. Directory *names* are not evidence of intent — `deliverables/`, `out/`,
and `dist/` are local scratch in one repo and published artefacts in the next.

**Fix:** dropped `deliverables/` from `private.paths`. Rules that stay are ones where the
name is unambiguous (`.venv/`, `__pycache__/`) or personal to this machine (`CLAUDE.md`).

**Test:** `test_deliverables_is_not_treated_as_private`

---

## 2026-08-02 — batched `git rm --cached` was O(N × index) and stranded a lock

**Kind:** bug

**Root cause:** two compounding mistakes in `untrack.py`.

First, batching. Removing 1,893 paths was split into batches to stay under the argv
limit — but *every* `git rm --cached` call rewrites the entire index, so N batches cost N
full rewrites of a 1,900-entry index. Measured: 14 batches removed 1,400 files in
**4 minutes** and still did not finish. The batch size was the problem, not the fix.

Second, the timeout. Each batch took ~17s against `common.git()`'s 15s default, so the
first batch was killed mid-index-write and left a stale `.git/index.lock`. The next run
then failed with git's "another git process seems to be running" — a confusing message
whose real cause was my own killed subprocess, not a concurrent editor.

The failure was invisible at first because the shell pipeline `python3 … 2>&1 | tail -3`
takes its exit status from `tail`, so a non-zero exit from the tool was swallowed and
five other repos appeared to succeed while this one silently had not.

**Fix:** one call, no batching, using `--pathspec-from-file=- --pathspec-file-nul` with
the list on stdin — unbounded length, one index rewrite, and NUL separation so filenames
containing spaces survive. `common.git()` gained an `input` parameter to allow it.
Timeout raised to 180s, and `apply()` now checks for `index.lock` up front and explains
what a stale one means instead of relaying git's message.

Result: 1,900 tracked files to 7, in 40s.

**Test:** `test_untrack_handles_many_files_in_one_call`,
`test_untrack_handles_filenames_with_spaces`, `test_untrack_refuses_when_index_locked`

---

## 2026-08-02 — the scanner blocked its own repository

**Kind:** surprise

**Root cause:** `preflight` found seven `block`-level secrets in `tools/test_tools.py` and
refused the run. It was completely right: the file contains a fake AWS key, a private-key
header, and several credential-shaped assignments, because those are the fixtures that
prove the scanner works. A secret scanner's test suite necessarily contains secrets.

The tempting fix — a `--force` flag — is exactly what WAT.md §6 forbids, and it would
have made every future block skippable in order to solve a problem in one file.

**Fix:** a per-line marker, `shipit:allow`, matching the convention gitleaks and
detect-secrets already use. It is not an override: it cannot be passed at the command
line, it exempts exactly one line, and it is committed next to the string it exempts so
it appears in review. Eleven fixture lines carry it.

Worth noting what this did *not* become: the rule "no override exists" survived intact.
A narrow, auditable, in-band exemption is a different thing from a flag that disables the
check.

**Test:** `test_inline_marker_exempts_a_line`, `test_marker_does_not_exempt_the_next_line`
