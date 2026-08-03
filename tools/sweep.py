'''Health report across every repository under a root directory.

Strictly read-only: nothing here writes to a repository, and no network call is made
beyond what `repo_scan` already does locally. One stalled repo is reported as stalled
and the sweep continues — see LESSONS.md, entry one.

    python tools/sweep.py [ROOT] [--json] [--dirty-only]
'''

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

from common import glob_hits, is_git_repo, load_config, path_hits, suffix_hits
from repo_scan import RepoState, scan

# Repos are scanned concurrently; each one is several subprocess round trips.
WORKERS = 8


@dataclass
class RepoRow:
    name: str
    path: str
    branch: str
    dirty: int
    ahead: int
    behind: int
    tracked: int
    has_remote: bool
    issues: list[str]
    stalled: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def find_repos(root: Path, skip: list[str] | None = None) -> list[Path]:
    '''Immediate subdirectories of `root` that are git repositories.'''
    skip = set(skip or [])
    if not root.exists():
        return []
    return sorted(
        p
        for p in root.iterdir()
        if p.is_dir() and p.name not in skip and is_git_repo(p)
    )


def enclosing_repo(start: Path, ceiling: Path | None = None) -> Path | None:
    '''The repository `start` sits inside, if any. Stops at `ceiling` (default: home).'''
    ceiling = ceiling or Path.home()
    current = start
    while True:
        if is_git_repo(current):
            return current
        if current == ceiling or current.parent == current:
            return None
        current = current.parent


def resolve_targets(target: Path | str | None, config: dict) -> list[Path]:
    '''Work out which repositories a sweep should cover.

    One repo when the target is one — `/sweep` inside a project reports that project,
    not the other eighteen. A directory of repos sweeps them all. With no argument the
    current directory decides, so the same command means "this repo" from inside one and
    "everything" from the projects folder.
    '''
    path = Path(target).expanduser().resolve() if target else Path.cwd()

    if is_git_repo(path):
        return [path]

    found = find_repos(path, config['sweep'].get('skip'))
    if found:
        return found

    # Not a repo and holding none: we may be in a subdirectory of one.
    enclosing = enclosing_repo(path)
    return [enclosing] if enclosing else []


def _issues(state: RepoState, config: dict) -> list[str]:
    '''Short, human-readable problems worth a line in the table.'''
    issues: list[str] = []

    if state.detached:
        issues.append('detached HEAD')
    elif state.branch and state.branch not in config['branch']['expected']:
        issues.append(f'on {state.branch}')

    if state.identity_name and state.identity_name != config['identity']['name']:
        issues.append(f'identity "{state.identity_name}"')

    if not state.remote:
        issues.append('no remote')
    if state.behind:
        issues.append(f'{state.behind} behind')
    if state.ahead:
        issues.append(f'{state.ahead} unpushed')

    # Junk or private files sitting in the index. Counted, not listed.
    junk_hits = 0
    private_hits = 0
    for change in state.changed:
        path = change.path
        if path_hits(path, config['junk']['paths']) or suffix_hits(
            path, config['junk']['suffixes']
        ):
            junk_hits += 1
        elif path_hits(path, config['private']['paths']) or glob_hits(
            path, config['private']['globs']
        ):
            private_hits += 1
    if junk_hits:
        issues.append(f'{junk_hits} junk file(s) uncommitted')
    if private_hits:
        issues.append(f'{private_hits} private file(s) uncommitted')

    if state.timed_out:
        issues.append(f'timed out: {",".join(state.timed_out)}')
    return issues


def sweep(
    root: Path | str | None = None,
    config: dict | None = None,
    all_repos: bool = False,
) -> list[RepoRow]:
    '''Scan the resolved target repositories concurrently.

    `all_repos` forces the full fleet from `config.sweep.root`, which is how you get the
    overview while standing inside a single project.
    '''
    config = config or load_config()
    if all_repos:
        fleet_root = Path(config['sweep']['root']).expanduser()
        repos = find_repos(fleet_root, config['sweep'].get('skip'))
    else:
        repos = resolve_targets(root, config)

    def row_for(path: Path) -> RepoRow:
        # 'normal' is enough here — sweep reports counts, never builds a commit spec.
        # 'all' cost 6.1s on the repo tracking a virtualenv and blew the timeout.
        state = scan(path, untracked='normal')
        return RepoRow(
            name=path.name,
            path=str(path),
            branch='DETACHED' if state.detached else (state.branch or '-'),
            dirty=state.dirty_count,
            ahead=state.ahead,
            behind=state.behind,
            tracked=state.tracked_count,
            has_remote=bool(state.remote),
            issues=_issues(state, config),
            stalled=bool(state.timed_out),
        )

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        return list(pool.map(row_for, repos))


def render(rows: list[RepoRow], dirty_only: bool = False) -> str:
    '''One scannable table plus a needs-attention section.'''
    if not rows:
        return 'no repositories found'

    shown = [r for r in rows if r.dirty or r.issues] if dirty_only else rows
    width = max((len(r.name) for r in shown), default=4)

    lines = [f'{"repo".ljust(width)}  {"branch".ljust(12)}  dirty  ahead  files']
    lines.append('-' * (width + 36))
    for row in sorted(shown, key=lambda r: (not r.issues, r.name)):
        lines.append(
            f'{row.name.ljust(width)}  {row.branch[:12].ljust(12)}  '
            f'{str(row.dirty).rjust(5)}  {str(row.ahead).rjust(5)}  {str(row.tracked).rjust(5)}'
        )

    flagged = [r for r in rows if r.issues]
    if flagged:
        lines.append('')
        lines.append('needs attention')
        for row in flagged:
            lines.append(f'  {row.name}: {"; ".join(row.issues)}')

    clean = len(rows) - len(flagged)
    lines.append('')
    lines.append(f'{len(rows)} repos — {clean} clean, {len(flagged)} flagged')
    return '\n'.join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Health report across repositories.')
    parser.add_argument(
        'root',
        nargs='?',
        default=None,
        help='a repo, or a directory of repos. Default: the current directory.',
    )
    parser.add_argument('--all', action='store_true', help='force the full fleet report')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--dirty-only', action='store_true')
    args = parser.parse_args(argv)

    rows = sweep(args.root, all_repos=args.all)

    if args.json:
        print(json.dumps([r.to_dict() for r in rows], indent=2))
    else:
        print(render(rows, dirty_only=args.dirty_only))
    return 0


if __name__ == '__main__':
    sys.exit(main())
