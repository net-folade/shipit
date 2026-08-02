'''Remove files from git while leaving them on disk.

This is the only tool in shipit that deletes anything from git, and it only ever runs
`git rm --cached`. Working-tree files are never touched.

It does NOT rewrite history. Untracking a file removes it from future commits; the blobs
stay in the existing history, so a repo that has already pushed a virtualenv stays the
same size on the remote. Reclaiming that needs a history rewrite, which is destructive
and is not this tool's job.

Dry run is the default. Nothing changes without --apply.

    python tools/untrack.py PATH --rule junk            # preview
    python tools/untrack.py PATH --rule junk --apply    # do it
    python tools/untrack.py PATH --path CLAUDE.md --apply
'''

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from common import GitError, git, git_lines, glob_hits, load_config, path_hits, suffix_hits

# Every `git rm --cached` call rewrites the whole index, so batching a file list into N
# calls costs N full rewrites — 19 batches over a 1,900-entry index took four minutes and
# still did not finish. `--pathspec-from-file=-` takes the entire list on stdin in one
# call, with no argv limit and one rewrite. See LESSONS.md.
RM_TIMEOUT = 180.0


@dataclass
class UntrackPlan:
    repo: str
    files: list[str]
    gitignore_additions: list[str]
    applied: bool = False
    removed: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def _matching(tracked: list[str], config: dict, rule: str) -> tuple[list[str], set[str]]:
    '''Tracked files matching a rule, plus the gitignore entries that would cover them.'''
    hits: list[str] = []
    entries: set[str] = set()

    junk, private = config['junk'], config['private']
    allow = set(private.get('allow', []))

    for path in tracked:
        if path.split('/')[-1] in allow or path in allow:
            continue
        hit = None
        if rule in ('junk', 'all'):
            hit = path_hits(path, junk['paths']) or suffix_hits(path, junk['suffixes'])
        if not hit and rule in ('private', 'all'):
            hit = path_hits(path, private['paths']) or glob_hits(path, private['globs'])
        if hit:
            hits.append(path)
            entries.add(hit if hit.endswith('/') or hit.startswith('*') else hit)
    return hits, entries


def plan(
    repo: Path | str,
    rule: str = 'all',
    explicit: list[str] | None = None,
    config: dict | None = None,
) -> UntrackPlan:
    '''Work out what would be untracked. Reads only.'''
    config = config or load_config()
    path = Path(repo).expanduser().resolve()
    tracked = git_lines(path, 'ls-files', '-z')

    if explicit:
        wanted = set(explicit)
        files = sorted(p for p in tracked if p in wanted or path_hits(p, list(wanted)))
        entries = set(explicit)
    else:
        files, entries = _matching(tracked, config, rule)
        files = sorted(files)

    existing = set()
    gitignore = path / '.gitignore'
    if gitignore.exists():
        existing = {line.strip() for line in gitignore.read_text().splitlines()}

    return UntrackPlan(
        repo=str(path),
        files=files,
        gitignore_additions=sorted(e for e in entries if e not in existing),
    )


def check_index_lock(repo: Path) -> None:
    '''Fail early and legibly on a stale lock rather than mid-way through a removal.'''
    lock = repo / '.git' / 'index.lock'
    if not lock.exists():
        return
    raise GitError(
        f'{lock} exists — another git process holds this repo, or one was killed and '
        'left the lock behind. Check with `lsof` and `ps`; if nothing is running, the '
        'lock is stale and can be deleted.'
    )


def apply(plan_: UntrackPlan) -> UntrackPlan:
    '''Execute a plan: git rm --cached, then extend .gitignore.'''
    path = Path(plan_.repo)
    if not plan_.files:
        return plan_

    check_index_lock(path)

    proc = git(
        path,
        'rm',
        '--cached',
        '--quiet',
        '--ignore-unmatch',
        '--pathspec-from-file=-',
        '--pathspec-file-nul',
        timeout=RM_TIMEOUT,
        input='\0'.join(plan_.files) + '\0',
    )
    if proc.returncode != 0:
        raise GitError(f'git rm --cached failed: {proc.stderr.strip()}')
    plan_.removed = len(plan_.files)

    if plan_.gitignore_additions:
        gitignore = path / '.gitignore'
        current = gitignore.read_text() if gitignore.exists() else ''
        if current and not current.endswith('\n'):
            current += '\n'
        block = '\n'.join(plan_.gitignore_additions)
        gitignore.write_text(f'{current}\n# untracked by shipit\n{block}\n')

    plan_.applied = True
    return plan_


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Untrack files without deleting them.')
    parser.add_argument('path', nargs='?', default='.')
    parser.add_argument('--rule', choices=['junk', 'private', 'all'], default='all')
    parser.add_argument('--path', dest='explicit', action='append', help='untrack this path')
    parser.add_argument('--apply', action='store_true', help='without this, nothing changes')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)

    plan_ = plan(args.path, rule=args.rule, explicit=args.explicit)

    if not args.json:
        print(f'{plan_.repo}')
        print(f'  {len(plan_.files)} tracked file(s) would be untracked (kept on disk)')
        for path in plan_.files[:20]:
            print(f'     {path}')
        if len(plan_.files) > 20:
            print(f'     … and {len(plan_.files) - 20} more')
        if plan_.gitignore_additions:
            print(f'  .gitignore additions: {", ".join(plan_.gitignore_additions)}')

    if args.apply and plan_.files:
        try:
            apply(plan_)
        except GitError as exc:
            print(f'FAILED: {exc}', file=sys.stderr)
            return 2
        if not args.json:
            print(f'  applied — {plan_.removed} file(s) untracked')
    elif not args.apply and not args.json:
        print('  dry run — pass --apply to make these changes')

    if args.json:
        print(json.dumps(plan_.to_dict(), indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
