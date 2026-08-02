'''Decide whether a repository is safe to commit, and say what is wrong if not.

Severities:
  block  a suspected secret. Stops /ship before anything is staged. Nothing overrides it.
  warn   junk, private files, oversized blobs, wrong branch, identity drift. Surfaced,
         never auto-fixed.
  info   observations worth printing but not acting on.

Entropy findings are `warn`, not `block`, deliberately: a lockfile hash and a real
credential look identical to an entropy test, and a false hard-stop that cannot be
overridden is worse than a warning that gets read. Regex matches — which name the
credential format they found — are what block.

    python tools/preflight.py [PATH] [--json]

Exit: 0 clean or info only, 1 warnings present, 2 blocked.
'''

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

from common import GitTimeout, git, git_lines, glob_hits, load_config, path_hits, suffix_hits
from repo_scan import RepoState, scan

BLOCK, WARN, INFO = 'block', 'warn', 'info'

# Content larger than this is never scanned line by line; it is flagged on size instead.
SCAN_BYTE_CAP = 2 * 1024 * 1024
# Tokens that could plausibly be credentials.
TOKEN_RE = re.compile(r'[A-Za-z0-9+/=_\-]{20,}')
# Commits inspected for authorship drift.
ATTRIBUTION_DEPTH = 50


@dataclass
class Finding:
    severity: str
    code: str
    message: str
    path: str | None = None
    detail: str | None = None


def shannon_entropy(value: str) -> float:
    '''Bits of entropy per character.'''
    if not value:
        return 0.0
    counts = Counter(value)
    length = len(value)
    return -sum((n / length) * math.log2(n / length) for n in counts.values())


def is_binary(data: bytes) -> bool:
    return b'\0' in data[:8000]


def _allowlisted(value: str, path: str, allow: dict) -> bool:
    '''True when a secret-shaped match is documentation or a placeholder.

    `exact` must match the whole captured value; `contains` may match a substring but
    holds only unambiguous placeholder markers. Substring-matching generic words like
    'test' would allow a real credential that merely contained one — see LESSONS.md.
    '''
    lowered = value.lower().strip('\'"')
    if lowered in {v.lower() for v in allow.get('exact', [])}:
        return True
    if any(marker.lower() in lowered for marker in allow.get('contains', [])):
        return True
    base = path.split('/')[-1]
    return any(base == p or path.endswith(p) for p in allow.get('paths', []))


def scan_content(text: str, path: str, config: dict) -> list[Finding]:
    '''Look for credentials in one file's text.'''
    findings: list[Finding] = []
    allow = config.get('secret_allowlist', {})
    thresholds = config['thresholds']

    marker = allow.get('inline_marker')

    for line_no, line in enumerate(text.splitlines(), start=1):
        if len(line) > 4000:  # minified bundles produce noise, not secrets
            continue
        if marker and marker in line:
            continue
        for rule in config['secret']:
            match = re.search(rule['pattern'], line)
            if not match:
                continue
            captured = match.group(len(match.groups())) if match.groups() else match.group(0)
            if _allowlisted(captured, path, allow):
                continue
            findings.append(
                Finding(
                    severity=BLOCK,
                    code=f'secret:{rule["name"]}',
                    message=f'possible {rule["name"]} in {path}:{line_no}',
                    path=path,
                    detail=f'line {line_no}',
                )
            )

        for token in TOKEN_RE.findall(line):
            if len(token) < thresholds['entropy_min_length']:
                continue
            if _allowlisted(token, path, allow):
                continue
            if shannon_entropy(token) > thresholds['entropy']:
                findings.append(
                    Finding(
                        severity=WARN,
                        code='secret:high-entropy',
                        message=f'high-entropy string in {path}:{line_no} — check it is not a key',
                        path=path,
                        detail=f'{len(token)} chars, entropy '
                        f'{shannon_entropy(token):.2f}',
                    )
                )
                break  # one entropy warning per line is enough

    return findings


def check_paths(paths: list[str], config: dict, prefix: str) -> list[Finding]:
    '''Classify a list of repo-relative paths against the junk and private rules.'''
    findings: list[Finding] = []
    junk, private = config['junk'], config['private']
    allow = set(private.get('allow', []))

    for path in paths:
        if path.split('/')[-1] in allow or path in allow:
            continue

        hit = path_hits(path, junk['paths']) or suffix_hits(path, junk['suffixes'])
        if hit:
            findings.append(
                Finding(
                    severity=WARN,
                    code=f'{prefix}:junk',
                    message=f'{path} matches junk rule "{hit}" — should not be in git',
                    path=path,
                    detail=hit,
                )
            )
            continue

        hit = path_hits(path, private['paths']) or glob_hits(path, private['globs'])
        if hit:
            findings.append(
                Finding(
                    severity=WARN,
                    code=f'{prefix}:private',
                    message=f'{path} matches private rule "{hit}" — meant to stay local',
                    path=path,
                    detail=hit,
                )
            )
    return findings


def check_attribution(repo: Path, config: dict) -> list[Finding]:
    '''Look for Claude in the author field or a Co-Authored-By trailer.

    The `Claude-Session:` URL trailer the CLI appends is NOT attribution. Grepping
    commit bodies for 'claude' once produced 59 false positives across six repos — see
    LESSONS.md — so this checks the author field and Co-Authored-By specifically.
    '''
    findings: list[Finding] = []
    sep, rec = '\x1f', '\x1e'
    try:
        proc = git(repo, 'log', f'-{ATTRIBUTION_DEPTH}', f'--format=%an{sep}%ae{sep}%b{rec}')
    except GitTimeout:
        return [Finding(WARN, 'attribution:timeout', 'could not read log to check authorship')]
    if proc.returncode != 0:
        return findings

    flagged = 0
    for record in proc.stdout.split(rec):
        if not record.strip():
            continue
        parts = record.split(sep)
        if len(parts) < 3:
            continue
        name, email, body = parts[0].strip(), parts[1].strip(), parts[2]
        if 'claude' in name.lower() or 'anthropic' in email.lower():
            flagged += 1
            continue
        for line in body.splitlines():
            if line.lower().startswith('co-authored-by:') and (
                'claude' in line.lower() or 'anthropic' in line.lower()
            ):
                flagged += 1
                break

    if flagged:
        findings.append(
            Finding(
                severity=WARN,
                code='attribution:claude',
                message=f'{flagged} of the last {ATTRIBUTION_DEPTH} commits credit Claude',
                detail='author field or Co-Authored-By trailer',
            )
        )
    return findings


def check_state(state: RepoState, config: dict) -> list[Finding]:
    '''Repository-level checks that do not depend on file contents.'''
    findings: list[Finding] = []

    canonical = config['identity']
    if state.identity_name and state.identity_name != canonical['name']:
        findings.append(
            Finding(
                severity=WARN,
                code='identity:name',
                message=f'git user.name is "{state.identity_name}", '
                f'canonical is "{canonical["name"]}" — splits the contribution graph',
                detail=state.identity_name,
            )
        )
    if state.identity_email and state.identity_email.lower() != canonical['email'].lower():
        findings.append(
            Finding(
                severity=WARN,
                code='identity:email',
                message=f'git user.email is "{state.identity_email}", '
                f'canonical is "{canonical["email"]}"',
                detail=state.identity_email,
            )
        )

    expected = config['branch']['expected']
    if state.detached:
        findings.append(Finding(WARN, 'branch:detached', 'HEAD is detached — commits will be lost'))
    elif state.branch and state.branch not in expected:
        findings.append(
            Finding(
                severity=WARN,
                code='branch:unexpected',
                message=f'on branch "{state.branch}", not {" or ".join(expected)}',
                detail=state.branch,
            )
        )

    if state.timed_out:
        findings.append(
            Finding(
                severity=WARN,
                code='scan:timeout',
                message=f'git timed out reading: {", ".join(state.timed_out)}',
            )
        )

    if not state.remote:
        findings.append(Finding(INFO, 'remote:none', 'no origin remote configured'))
    if state.behind:
        findings.append(
            Finding(
                severity=WARN,
                code='sync:behind',
                message=f'{state.behind} commit(s) behind upstream — pull before pushing',
            )
        )
    return findings


def preflight(repo: Path | str, config: dict | None = None) -> dict:
    '''Full pre-commit assessment of one repository.'''
    config = config or load_config()
    path = Path(repo).expanduser().resolve()
    state = scan(path)

    if not state.is_repo:
        return {
            'repo': str(path),
            'ok': False,
            'findings': [asdict(Finding(BLOCK, 'repo:invalid', state.error or 'not a repository'))],
            'state': state.to_dict(),
        }

    findings: list[Finding] = []
    findings += check_state(state, config)
    findings += check_attribution(path, config)

    # Files that would go into a commit.
    candidates = [c.path for c in state.changed if not c.is_deleted]
    findings += check_paths(candidates, config, prefix='staged')

    # Junk and private files already tracked. This is the flask_image_splitter case:
    # 1,892 tracked .venv/ files that no amount of care at commit time would surface.
    try:
        tracked = git_lines(path, 'ls-files', '-z')
    except GitTimeout:
        tracked = []
    tracked_findings = check_paths(tracked, config, prefix='tracked')
    # Collapse per-file noise: 1,892 findings help nobody.
    grouped: dict[str, list[str]] = {}
    for finding in tracked_findings:
        grouped.setdefault(finding.detail or finding.code, []).append(finding.path or '')
    for rule, hit_paths in sorted(grouped.items()):
        findings.append(
            Finding(
                severity=WARN,
                code='tracked:junk-or-private',
                message=f'{len(hit_paths)} tracked file(s) match "{rule}" — untrack them',
                path=hit_paths[0] if len(hit_paths) == 1 else None,
                detail=f'{rule} ({len(hit_paths)} files)',
            )
        )

    # Size and content scan of the candidate files.
    max_bytes = int(config['thresholds']['large_file_mb'] * 1024 * 1024)
    for rel in candidates:
        target = path / rel
        if not target.is_file():
            continue
        try:
            size = target.stat().st_size
        except OSError:
            continue
        if size > max_bytes:
            findings.append(
                Finding(
                    severity=WARN,
                    code='size:large',
                    message=f'{rel} is {size / 1024 / 1024:.1f} MB',
                    path=rel,
                )
            )
        if size > SCAN_BYTE_CAP:
            continue
        try:
            raw = target.read_bytes()
        except OSError:
            continue
        if is_binary(raw):
            continue
        findings += scan_content(raw.decode('utf-8', errors='replace'), rel, config)

    blocked = [f for f in findings if f.severity == BLOCK]
    warned = [f for f in findings if f.severity == WARN]
    order = {BLOCK: 0, WARN: 1, INFO: 2}
    findings.sort(key=lambda f: order[f.severity])

    return {
        'repo': str(path),
        'ok': not blocked,
        'blocked': bool(blocked),
        'counts': {'block': len(blocked), 'warn': len(warned), 'total': len(findings)},
        'findings': [asdict(f) for f in findings],
        'state': state.to_dict(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Pre-commit safety check for one repository.')
    parser.add_argument('path', nargs='?', default='.')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)

    report = preflight(args.path)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        state = report['state']
        print(f'{report["repo"]}')
        print(f'  branch {state.get("branch")}   changed {state.get("dirty_count", 0)}')
        if not report['findings']:
            print('  clean — nothing to report')
        for finding in report['findings']:
            mark = {'block': 'BLOCK', 'warn': 'warn ', 'info': 'info '}[finding['severity']]
            print(f'  {mark}  {finding["message"]}')

    if report.get('blocked'):
        return 2
    return 1 if report['counts']['warn'] else 0


if __name__ == '__main__':
    sys.exit(main())
