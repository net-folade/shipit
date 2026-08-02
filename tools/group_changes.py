'''Propose atomic commit groups from a repository's changed files.

This tool *proposes*; the model disposes. Grouping by directory and change kind is
mechanical and belongs here. Deciding that two groups are really one change, or naming
what a group does, needs judgement and stays with the model — see WAT.md §1.

Groups come back ordered so the resulting history reads sensibly: config and build
changes first, then source, then tests, then docs.

    python tools/group_changes.py [PATH] [--json]
'''

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from common import load_config, path_hits, suffix_hits
from repo_scan import scan

# Ordered: lower sorts earlier in the proposed commit sequence.
KIND_ORDER = {
    'build': 0,
    'config': 1,
    'source': 2,
    'test': 3,
    'docs': 4,
    'asset': 5,
    'other': 6,
}

BUILD_FILES = {
    'pyproject.toml', 'setup.py', 'setup.cfg', 'requirements.txt', 'uv.lock',
    'package.json', 'package-lock.json', 'yarn.lock', 'pnpm-lock.yaml',
    'Dockerfile', 'docker-compose.yml', 'Makefile', 'go.mod', 'Cargo.toml',
}
CONFIG_SUFFIXES = ('.toml', '.ini', '.cfg', '.yaml', '.yml', '.json', '.env.example')
DOC_SUFFIXES = ('.md', '.rst', '.txt', '.adoc')
ASSET_SUFFIXES = ('.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp', '.ico', '.pdf', '.woff2')
SOURCE_SUFFIXES = ('.py', '.js', '.ts', '.tsx', '.jsx', '.go', '.rs', '.rb', '.java', '.sh', '.tf')

# Suggested conventional-commit type per kind. The model overrides these freely.
KIND_TO_TYPE = {
    'build': 'build',
    'config': 'chore',
    'source': 'feat',
    'test': 'test',
    'docs': 'docs',
    'asset': 'chore',
    'other': 'chore',
}


@dataclass
class Group:
    '''A proposed commit: files that plausibly belong in one change.'''

    key: str
    kind: str
    scope: str | None
    files: list[str]
    suggested_type: str

    def to_dict(self) -> dict:
        return asdict(self)


def classify(path: str) -> str:
    '''Bucket one path by what kind of change it represents.'''
    base = path.split('/')[-1]
    parts = path.split('/')

    if base in BUILD_FILES:
        return 'build'
    if base.startswith('test_') or base.endswith('_test.py') or 'tests' in parts or 'test' in parts:
        return 'test'
    if base.startswith('.') and base not in ('.gitignore', '.env.example'):
        return 'config'
    if base in ('.gitignore', '.gitattributes', '.dockerignore'):
        return 'config'
    if path.endswith(DOC_SUFFIXES):
        return 'docs'
    if path.endswith(ASSET_SUFFIXES):
        return 'asset'
    if path.endswith(SOURCE_SUFFIXES):
        return 'source'
    if path.endswith(CONFIG_SUFFIXES):
        return 'config'
    return 'other'


def scope_of(path: str) -> str | None:
    '''The directory that best names a change, or None at the repo root.

    Skips a leading src/ or lib/ wrapper, which names nothing useful.
    '''
    parts = path.split('/')
    if len(parts) == 1:
        return None
    head = parts[0]
    if head in ('src', 'lib', 'app') and len(parts) > 2:
        return parts[1]
    return head


def group_changes(repo: Path | str, config: dict | None = None) -> list[Group]:
    '''Propose commit groups for everything currently changed in `repo`.

    Junk paths are excluded: they should be untracked, not committed. preflight.py
    reports them, and untrack.py fixes them.
    '''
    config = config or load_config()
    state = scan(repo)
    junk = config['junk']

    buckets: dict[tuple[str, str | None], list[str]] = {}
    for change in state.changed:
        path = change.path
        if change.is_deleted:
            kind = 'other'
        else:
            if path_hits(path, junk['paths']) or suffix_hits(path, junk['suffixes']):
                continue
            kind = classify(path)
        buckets.setdefault((kind, scope_of(path)), []).append(path)

    groups = [
        Group(
            key=f'{kind}:{scope or "root"}',
            kind=kind,
            scope=scope,
            files=sorted(files),
            suggested_type=KIND_TO_TYPE[kind],
        )
        for (kind, scope), files in buckets.items()
    ]
    groups.sort(key=lambda g: (KIND_ORDER[g.kind], g.scope or ''))
    return groups


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Propose atomic commit groups.')
    parser.add_argument('path', nargs='?', default='.')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)

    groups = group_changes(args.path)

    if args.json:
        print(json.dumps([g.to_dict() for g in groups], indent=2))
        return 0

    if not groups:
        print('nothing to commit')
        return 0
    for i, group in enumerate(groups, start=1):
        scope = f'({group.scope})' if group.scope else ''
        print(f'{i}. {group.suggested_type}{scope}  [{group.kind}]  {len(group.files)} file(s)')
        for path in group.files:
            print(f'     {path}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
