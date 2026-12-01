'''Apply a commit spec, exactly and deterministically.

Spec is JSON: [{"files": ["a.py", "b.py"], "message": "feat(api): add ranking endpoint"}, ...]

Every commit stages exactly the files the spec names — no `git add -A`/`git add .`
anywhere in this repo (WAT.md §6). That's what makes "atomic commits" real instead of a hope.

The spec is re-checked against preflight before staging; a file that blocks is refused
outright, and there is no --force override.

    python tools/commit.py --spec spec.json [PATH]
    python tools/commit.py --spec - [PATH]        # read spec from stdin
'''

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

from common import GitError, git, git_lines, load_config
from preflight import preflight
from repo_scan import _parse_status


class CommitRefused(RuntimeError):
    '''The spec was rejected before anything was staged.'''


# `--only`'s pathspec matching is roughly linear in file count: a 1,894-file untrack
# commit took ~21s against the default 15s git_timeout, timed out, and left a stale
# index.lock. untrack.py already gives its own bulk `rm --cached` a 180s floor for the
# same reason — match it here rather than re-deriving the number per commit size.
COMMIT_TIMEOUT = 180.0


@dataclass
class Applied:
    message: str
    sha: str
    files: list[str]


def validate_spec(spec: list[dict], config: dict) -> None:
    '''Structural checks. Raises CommitRefused with a specific reason.'''
    if not isinstance(spec, list) or not spec:
        raise CommitRefused('spec must be a non-empty list')

    commit_cfg = config['commit']
    seen: dict[str, int] = {}

    for i, entry in enumerate(spec):
        if not isinstance(entry, dict):
            raise CommitRefused(f'entry {i} is not an object')
        files, message = entry.get('files'), entry.get('message')
        if not files or not isinstance(files, list):
            raise CommitRefused(f'entry {i} has no files')
        if not message or not isinstance(message, str):
            raise CommitRefused(f'entry {i} has no message')

        subject = message.splitlines()[0]
        if len(subject) > commit_cfg['max_subject_length']:
            raise CommitRefused(
                f'entry {i} subject is {len(subject)} chars, '
                f'limit is {commit_cfg["max_subject_length"]}: {subject!r}'
            )
        prefix = subject.split(':')[0].split('(')[0].strip()
        if prefix not in commit_cfg['types']:
            raise CommitRefused(
                f'entry {i} type {prefix!r} is not conventional; '
                f'expected one of {", ".join(commit_cfg["types"])}'
            )
        for path in files:
            if path in seen:
                raise CommitRefused(f'{path} appears in entries {seen[path]} and {i}')
            seen[path] = i


def check_not_blocked(repo: Path, spec: list[dict], config: dict) -> None:
    '''Refuse the whole spec if any named file has a blocking finding.'''
    report = preflight(repo, config)
    blocked = {
        f['path'] for f in report['findings'] if f['severity'] == 'block' and f.get('path')
    }
    if not blocked:
        return
    named = {p for entry in spec for p in entry['files']}
    collision = sorted(blocked & named)
    if collision:
        raise CommitRefused(
            'refusing to commit files with suspected secrets: ' + ', '.join(collision)
        )


def apply_spec(
    repo: Path | str,
    spec: list[dict],
    config: dict | None = None,
    dry_run: bool = False,
) -> list[Applied]:
    '''Stage and commit each entry in order. Returns what was committed.'''
    config = config or load_config()
    path = Path(repo).expanduser().resolve()

    validate_spec(spec, config)
    check_not_blocked(path, spec, config)

    if dry_run:
        return [
            Applied(message=e['message'], sha='(dry-run)', files=list(e['files'])) for e in spec
        ]

    applied: list[Applied] = []
    for entry in spec:
        files, message = entry['files'], entry['message']

        # A file already `git rm`'d before /shipit runs is fully staged already — nothing
        # in the worktree left for `-A` to reconcile, and re-adding it raises "pathspec
        # did not match any files". Only pass along files that still have a pending
        # worktree change.
        status = git(path, 'status', '--porcelain=v1', '-z', '--', *files)
        pending = {c.path for c in _parse_status(status.stdout) if c.worktree_status != ' '}
        to_add = [f for f in files if f in pending]

        # `--` separates paths from revisions, so a file named like a branch is safe.
        # `-A` here is scoped to the named pathspecs only — it picks up deletions of
        # exactly those files. It is not `git add -A` over the worktree.
        if to_add:
            staged = git(path, 'add', '-A', '--', *to_add)
            if staged.returncode != 0:
                raise GitError(f'failed to stage {to_add}: {staged.stderr.strip()}')

        if config['commit']['session_trailer'] is False and 'Claude-Session:' in message:
            message = '\n'.join(
                line for line in message.splitlines() if not line.startswith('Claude-Session:')
            ).rstrip()

        committed = git(path, 'commit', '-m', message, '--only', '--', *files, timeout=COMMIT_TIMEOUT)
        if committed.returncode != 0:
            # `--only` pathspec matching can't see an already-staged deletion of a path
            # that's also just been gitignored (a git quirk: `git diff --cached` shows it
            # staged, but the pathspec resolves as if nothing matched). Safe to fall back
            # to a plain commit only once the staged set is verified to be exactly this
            # entry's files — otherwise an unrelated staged file could ride along.
            staged_now = set(git_lines(path, 'diff', '--cached', '--name-only', '-z'))
            if staged_now == set(files):
                committed = git(path, 'commit', '-m', message, timeout=COMMIT_TIMEOUT)
            if committed.returncode != 0:
                stderr = committed.stderr.strip() or committed.stdout.strip()
                raise GitError(f'commit failed for {message!r}: {stderr}')

        sha = git(path, 'rev-parse', 'HEAD').stdout.strip()
        applied.append(Applied(message=message.splitlines()[0], sha=sha[:8], files=list(files)))

    return applied


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Apply a commit spec.')
    parser.add_argument('path', nargs='?', default='.')
    parser.add_argument('--spec', required=True, help='path to spec JSON, or - for stdin')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)

    raw = sys.stdin.read() if args.spec == '-' else Path(args.spec).read_text()
    spec = json.loads(raw)

    try:
        applied = apply_spec(args.path, spec, dry_run=args.dry_run)
    except (CommitRefused, GitError) as exc:
        print(f'REFUSED: {exc}', file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps([a.__dict__ for a in applied], indent=2))
    else:
        for entry in applied:
            print(f'{entry.sha}  {entry.message}  ({len(entry.files)} file(s))')
    return 0


if __name__ == '__main__':
    sys.exit(main())
