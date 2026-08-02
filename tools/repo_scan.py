'''Read one git repository's state into a structured, JSON-serialisable form.

Read-only. This module never writes to a repository. Every git call is timeout-bounded,
and a timeout is recorded on the result rather than raised — a fleet report over twenty
repos must not die because one of them stalls.

    python tools/repo_scan.py [PATH] [--json]
'''

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from common import GitTimeout, git, git_lines, is_git_repo

# Status codes from `git status --porcelain=v1`, in the two-character XY form.
UNTRACKED = '??'
IGNORED = '!!'


@dataclass
class ChangedFile:
    '''One entry from git status.'''

    path: str
    index_status: str  # X — staged side
    worktree_status: str  # Y — unstaged side
    orig_path: str | None = None  # set for renames and copies

    @property
    def is_untracked(self) -> bool:
        return self.index_status == '?' and self.worktree_status == '?'

    @property
    def is_staged(self) -> bool:
        return self.index_status not in (' ', '?')

    @property
    def is_deleted(self) -> bool:
        return 'D' in (self.index_status, self.worktree_status)


@dataclass
class RepoState:
    '''Everything shipit needs to know about one repository.'''

    path: str
    is_repo: bool = False
    branch: str | None = None
    detached: bool = False
    changed: list[ChangedFile] = field(default_factory=list)
    ahead: int = 0
    behind: int = 0
    has_upstream: bool = False
    remote: str | None = None
    tracked_count: int = 0
    identity_name: str | None = None
    identity_email: str | None = None
    head_sha: str | None = None
    has_commits: bool = False
    timed_out: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def dirty_count(self) -> int:
        return len(self.changed)

    def to_dict(self) -> dict:
        data = asdict(self)
        data['dirty_count'] = self.dirty_count
        data['staged_count'] = sum(1 for c in self.changed if c.is_staged)
        data['untracked_count'] = sum(1 for c in self.changed if c.is_untracked)
        return data


def _parse_status(raw: str) -> list[ChangedFile]:
    '''Parse `git status --porcelain=v1 -z` output.

    NUL-separated. Rename and copy entries are followed by a second NUL-terminated field
    holding the original path, so the stream cannot be split naively.
    '''
    tokens = raw.split('\0')
    out: list[ChangedFile] = []
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if len(entry) < 4:
            continue
        index_status, worktree_status, path = entry[0], entry[1], entry[3:]
        orig = None
        is_rename = {index_status, worktree_status} & {'R', 'C'}
        if is_rename and i < len(tokens):
            orig = tokens[i]
            i += 1
        out.append(
            ChangedFile(
                path=path,
                index_status=index_status,
                worktree_status=worktree_status,
                orig_path=orig,
            )
        )
    return out


def scan(repo: Path | str, untracked: str = 'all') -> RepoState:
    '''Collect the state of one repository. Never raises for an ordinary bad repo.

    `untracked` is 'all' or 'normal'. Use 'all' when the file list feeds a commit spec —
    'normal' collapses a new directory into one entry and would stage a stub. Use
    'normal' when only counts matter: on a repo tracking a virtualenv, 'all' measured
    6.1s against 0.03s, because it stats every tracked file. See LESSONS.md.
    '''
    path = Path(repo).expanduser().resolve()
    state = RepoState(path=str(path))

    if not path.exists():
        state.error = 'path does not exist'
        return state
    if not is_git_repo(path):
        state.error = 'not a git repository'
        return state
    state.is_repo = True

    def attempt(label: str, fn):
        '''Run one probe, recording a timeout instead of propagating it.'''
        try:
            return fn()
        except GitTimeout:
            state.timed_out.append(label)
            return None

    # HEAD. A repo with no commits yet is normal, not an error.
    def _head():
        proc = git(path, 'rev-parse', 'HEAD')
        return proc.stdout.strip() if proc.returncode == 0 else None

    state.head_sha = attempt('head', _head)
    state.has_commits = state.head_sha is not None

    def _branch():
        proc = git(path, 'rev-parse', '--abbrev-ref', 'HEAD')
        if proc.returncode == 0:
            return proc.stdout.strip()
        # Unborn HEAD — a repo with no commits yet. rev-parse fails there, but the
        # branch is already chosen and symbolic-ref reports it.
        proc = git(path, 'symbolic-ref', '--short', 'HEAD')
        return proc.stdout.strip() if proc.returncode == 0 else None

    branch = attempt('branch', _branch)
    if branch == 'HEAD':
        state.detached = True
        state.branch = None
    else:
        state.branch = branch

    state.changed = attempt('status', lambda: _parse_status(
        git(path, 'status', '--porcelain=v1', '-z', f'--untracked-files={untracked}').stdout
    )) or []

    # Ahead/behind is local-only, but @{u} exits non-zero with no upstream configured.
    def _tracking() -> tuple[bool, int, int]:
        proc = git(path, 'rev-list', '--left-right', '--count', 'HEAD...@{u}')
        if proc.returncode != 0:
            return False, 0, 0
        parts = proc.stdout.split()
        if len(parts) != 2:
            return False, 0, 0
        return True, int(parts[0]), int(parts[1])

    tracking = attempt('tracking', _tracking)
    if tracking:
        state.has_upstream, state.ahead, state.behind = tracking

    def _remote():
        proc = git(path, 'remote', 'get-url', 'origin')
        return proc.stdout.strip() if proc.returncode == 0 else None

    state.remote = attempt('remote', _remote)

    state.tracked_count = len(attempt('ls-files', lambda: git_lines(path, 'ls-files', '-z')) or [])

    def _identity() -> tuple[str | None, str | None]:
        name = git(path, 'config', 'user.name').stdout.strip() or None
        email = git(path, 'config', 'user.email').stdout.strip() or None
        return name, email

    identity = attempt('identity', _identity)
    if identity:
        state.identity_name, state.identity_email = identity

    return state


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Scan one git repository.')
    parser.add_argument('path', nargs='?', default='.', help='repository path')
    parser.add_argument('--json', action='store_true', help='emit JSON')
    args = parser.parse_args(argv)

    state = scan(args.path)

    if args.json:
        print(json.dumps(state.to_dict(), indent=2))
        return 0 if state.is_repo else 1

    if not state.is_repo:
        print(f'{state.path}: {state.error}')
        return 1
    branch = 'DETACHED' if state.detached else (state.branch or '(no branch)')
    print(f'{state.path}')
    print(f'  branch   {branch}')
    print(f'  changed  {state.dirty_count}')
    print(f'  ahead    {state.ahead}   behind {state.behind}   upstream={state.has_upstream}')
    print(f'  tracked  {state.tracked_count}')
    print(f'  identity {state.identity_name} <{state.identity_email}>')
    if state.timed_out:
        print(f'  TIMED OUT on: {", ".join(state.timed_out)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
