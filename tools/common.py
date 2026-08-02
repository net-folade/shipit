'''Shared helpers: hardened git invocation, config loading, path matching.

Every git call in this repo goes through `git()`. See LESSONS.md, entry one: a git call
can block indefinitely for reasons not worth chasing, so none of them may run without a
timeout. A timeout is a normal, reported result here — never a hang.
'''

from __future__ import annotations

import fnmatch
import os
import subprocess
import tomllib
from functools import lru_cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = REPO_ROOT / 'config' / 'patterns.toml'


class GitError(RuntimeError):
    '''A git call failed in a way the caller must handle.'''


class GitTimeout(GitError):
    '''A git call exceeded its timeout.'''


def _git_env() -> dict[str, str]:
    '''Environment that makes git fail fast instead of waiting on a human.'''
    env = os.environ.copy()
    env['GIT_TERMINAL_PROMPT'] = '0'
    env['GIT_SSH_COMMAND'] = 'ssh -o BatchMode=yes -o ConnectTimeout=5'
    env['GIT_ASKPASS'] = 'true'
    env['GIT_OPTIONAL_LOCKS'] = '0'
    env['LC_ALL'] = 'C'
    return env


def git(
    repo: Path | str,
    *args: str,
    timeout: float | None = None,
    check: bool = False,
    input: str | None = None,
) -> subprocess.CompletedProcess[str]:
    '''Run a git command in `repo`.

    Raises GitTimeout on timeout, and GitError on non-zero exit only when `check`.
    Otherwise the caller inspects `.returncode` — many git non-zero exits are just
    answers ('no upstream configured'), not failures.

    `input` feeds stdin, which is what makes `--pathspec-from-file=-` usable: it takes
    an unbounded file list in one call, instead of batching around the argv limit.
    '''
    if timeout is None:
        timeout = float(load_config()['thresholds']['git_timeout'])
    cmd = ['git', '-C', str(repo), *args]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_git_env(),
            input=input,
        )
    except subprocess.TimeoutExpired as exc:
        raise GitTimeout(f'timed out after {timeout}s: {" ".join(cmd)}') from exc
    if check and proc.returncode != 0:
        raise GitError(f'git failed ({proc.returncode}): {" ".join(cmd)}\n{proc.stderr.strip()}')
    return proc


def git_lines(repo: Path | str, *args: str, timeout: float | None = None) -> list[str]:
    '''Run git and return stdout split on NUL, empty entries dropped.

    Always pass `-z` in `args` when using this — NUL separation is the only parsing that
    survives filenames containing spaces, quotes, or newlines.
    '''
    proc = git(repo, *args, timeout=timeout)
    if proc.returncode != 0:
        return []
    return [p for p in proc.stdout.split('\0') if p]


@lru_cache(maxsize=1)
def load_config(path: str | None = None) -> dict:
    '''Load and cache patterns.toml.'''
    target = Path(path) if path else CONFIG_PATH
    with open(target, 'rb') as fh:
        return tomllib.load(fh)


def is_git_repo(path: Path) -> bool:
    return (path / '.git').exists()


def path_hits(path: str, entries: list[str]) -> str | None:
    '''Match a repo-relative posix path against config path entries.

    An entry ending in '/' is a directory: it matches anywhere in the path.
    An entry without one matches a full path or a bare basename.
    '''
    parts = path.split('/')
    for entry in entries:
        if entry.endswith('/'):
            directory = entry[:-1]
            if directory in parts[:-1] or path.startswith(entry):
                return entry
        elif path == entry or parts[-1] == entry or path.startswith(entry + '/'):
            return entry
    return None


def glob_hits(path: str, globs: list[str]) -> str | None:
    '''Match a path against fnmatch globs, testing both full path and basename.'''
    base = path.split('/')[-1]
    for pattern in globs:
        if fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(base, pattern):
            return pattern
    return None


def suffix_hits(path: str, suffixes: list[str]) -> str | None:
    for suffix in suffixes:
        if path.endswith(suffix):
            return suffix
    return None
