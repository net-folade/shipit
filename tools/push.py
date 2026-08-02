'''Push the current branch, and verify the remote actually moved.

Never force-pushes. There is no flag for it, deliberately — see WAT.md §6. A push that
would not fast-forward is reported and refused, not forced through.

Verification matters: a push can report success while the remote ref is unchanged. This
compares the local HEAD against `ls-remote` afterwards and fails loudly if they differ.

    python tools/push.py [PATH] [--json]
'''

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from common import GitTimeout, git
from repo_scan import scan

FORBIDDEN = {'--force', '-f', '--force-with-lease', '--mirror', '--delete'}


class PushRefused(RuntimeError):
    '''The push was rejected before it was attempted.'''


@dataclass
class PushResult:
    pushed: bool
    branch: str | None
    remote: str | None
    local_sha: str | None
    remote_sha: str | None
    verified: bool
    message: str


def remote_sha(repo: Path, branch: str, timeout: float = 20.0) -> str | None:
    '''Ask the remote what it has for `branch`. None if unreachable.'''
    try:
        proc = git(repo, 'ls-remote', '--exit-code', 'origin', f'refs/heads/{branch}',
                   timeout=timeout)
    except GitTimeout:
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    return proc.stdout.split()[0]


def push(repo: Path | str, dry_run: bool = False) -> PushResult:
    '''Push the checked-out branch to origin and confirm the remote ref advanced.'''
    path = Path(repo).expanduser().resolve()
    state = scan(path)

    if not state.is_repo:
        raise PushRefused(state.error or 'not a repository')
    if state.detached:
        raise PushRefused('HEAD is detached — refusing to push')
    if not state.branch:
        raise PushRefused('no branch checked out')
    if not state.remote:
        raise PushRefused('no origin remote configured')
    if not state.has_commits:
        raise PushRefused('no commits to push')
    if state.behind:
        raise PushRefused(
            f'{state.behind} commit(s) behind origin/{state.branch} — '
            'pull first; this tool will not force'
        )
    if state.has_upstream and state.ahead == 0:
        return PushResult(
            pushed=False,
            branch=state.branch,
            remote=state.remote,
            local_sha=state.head_sha,
            remote_sha=state.head_sha,
            verified=True,
            message='already up to date — nothing to push',
        )

    before = remote_sha(path, state.branch)

    if dry_run:
        return PushResult(
            pushed=False,
            branch=state.branch,
            remote=state.remote,
            local_sha=state.head_sha,
            remote_sha=before,
            verified=False,
            message=f'dry run — would push {state.ahead} commit(s) to origin/{state.branch}',
        )

    args = ['push', 'origin', f'HEAD:refs/heads/{state.branch}']
    if not state.has_upstream:
        args = ['push', '--set-upstream', 'origin', state.branch]
    assert not (FORBIDDEN & set(args)), 'force flags are not permitted'

    proc = git(path, *args, timeout=90)
    if proc.returncode != 0:
        raise PushRefused(f'push rejected: {(proc.stderr or proc.stdout).strip()}')

    after = remote_sha(path, state.branch)
    verified = after is not None and after == state.head_sha

    return PushResult(
        pushed=True,
        branch=state.branch,
        remote=state.remote,
        local_sha=state.head_sha,
        remote_sha=after,
        verified=verified,
        message=(
            f'pushed to origin/{state.branch}'
            if verified
            else 'push reported success but the remote ref does not match local HEAD — check it'
        ),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Push the current branch and verify it.')
    parser.add_argument('path', nargs='?', default='.')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)

    try:
        result = push(args.path, dry_run=args.dry_run)
    except PushRefused as exc:
        print(f'REFUSED: {exc}', file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(asdict(result), indent=2))
    else:
        print(result.message)
    return 0 if (result.verified or not result.pushed) else 1


if __name__ == '__main__':
    sys.exit(main())
