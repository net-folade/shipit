'''Tests for the shipit tools.

Every test builds its own repository in tmp_path. No test reads or writes a real repo,
and nothing here touches the network.
'''

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import common
import pytest
from common import GitTimeout, git, load_config, path_hits
from preflight import check_attribution, preflight, scan_content, shannon_entropy
from repo_scan import _parse_status, scan

CANONICAL_NAME = 'Folade'
CANONICAL_EMAIL = 'Foladeakhibi@gmail.com'


def run(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ['git', '-C', str(repo), *args], capture_output=True, text=True, check=True
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    '''A repo with one commit, configured with the canonical identity.'''
    path = tmp_path / 'sample'
    path.mkdir()
    subprocess.run(['git', 'init', '-q', str(path)], check=True, capture_output=True)
    run(path, 'symbolic-ref', 'HEAD', 'refs/heads/main')
    run(path, 'config', 'user.name', CANONICAL_NAME)
    run(path, 'config', 'user.email', CANONICAL_EMAIL)
    run(path, 'config', 'commit.gpgsign', 'false')
    # A global excludesfile on the developer's machine must not change test outcomes —
    # phase 6 installs one, and it ignores .venv/ and CLAUDE.md, which several tests plant.
    run(path, 'config', 'core.excludesFile', '/dev/null')
    (path / 'README.md').write_text('# sample\n')
    run(path, 'add', 'README.md')
    run(path, 'commit', '-q', '-m', 'chore: init')
    return path


@pytest.fixture
def config() -> dict:
    return load_config()


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------


def test_every_secret_pattern_compiles(config):
    '''LESSONS.md: a badly-quoted regex in patterns.toml must fail here, not in /shipit.'''
    assert config['secret'], 'no secret patterns loaded'
    for rule in config['secret']:
        re.compile(rule['pattern'])


def test_config_has_required_sections(config):
    for section in ('identity', 'commit', 'thresholds', 'junk', 'private', 'branch'):
        assert section in config


# --------------------------------------------------------------------------
# common.git
# --------------------------------------------------------------------------


def test_git_call_times_out_cleanly(repo, monkeypatch):
    '''LESSONS.md entry one: a stalled git call surfaces as GitTimeout, never a hang.'''

    def fake_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd='git', timeout=0.01)

    monkeypatch.setattr(common.subprocess, 'run', fake_run)
    with pytest.raises(GitTimeout):
        git(repo, 'status')


def test_git_env_disables_prompting(repo):
    env = common._git_env()
    assert env['GIT_TERMINAL_PROMPT'] == '0'
    assert 'BatchMode=yes' in env['GIT_SSH_COMMAND']


def test_scan_records_timeout_instead_of_raising(repo, monkeypatch):
    '''One stalled repo must not kill a twenty-repo sweep.'''
    real_run = common.subprocess.run
    calls = {'n': 0}

    def flaky(*args, **kwargs):
        calls['n'] += 1
        if calls['n'] == 3:
            raise subprocess.TimeoutExpired(cmd='git', timeout=0.01)
        return real_run(*args, **kwargs)

    monkeypatch.setattr(common.subprocess, 'run', flaky)
    state = scan(repo)
    assert state.is_repo
    assert state.timed_out, 'timeout should be recorded on the state'


# --------------------------------------------------------------------------
# repo_scan
# --------------------------------------------------------------------------


def test_scan_reads_basic_state(repo):
    state = scan(repo)
    assert state.is_repo
    assert state.branch == 'main'
    assert state.has_commits
    assert state.tracked_count == 1
    assert state.identity_name == CANONICAL_NAME
    assert state.dirty_count == 0


def test_scan_non_repo(tmp_path):
    state = scan(tmp_path)
    assert not state.is_repo
    assert state.error == 'not a git repository'


def test_scan_missing_path(tmp_path):
    state = scan(tmp_path / 'nope')
    assert not state.is_repo
    assert state.error == 'path does not exist'


def test_scan_detects_changes(repo):
    (repo / 'README.md').write_text('# changed\n')
    (repo / 'new.py').write_text('x = 1\n')
    state = scan(repo)
    assert state.dirty_count == 2
    paths = {c.path for c in state.changed}
    assert paths == {'README.md', 'new.py'}
    assert any(c.is_untracked for c in state.changed)


def test_scan_lists_untracked_files_individually(repo):
    '''`-uall`, not `-unormal`: a new directory must not collapse to one `app/` entry.'''
    (repo / 'app' / 'inner').mkdir(parents=True)
    (repo / 'app' / 'main.py').write_text('x = 1\n')
    (repo / 'app' / 'inner' / 'util.py').write_text('y = 2\n')

    paths = {c.path for c in scan(repo).changed}
    assert paths == {'app/main.py', 'app/inner/util.py'}
    assert 'app/' not in paths


def test_status_parser_handles_spaces_and_renames():
    '''NUL parsing is the only thing that survives odd filenames.'''
    raw = ' M my file.py\0?? other file.txt\0R  new name.py\0old name.py\0'
    parsed = _parse_status(raw)
    assert [c.path for c in parsed] == ['my file.py', 'other file.txt', 'new name.py']
    assert parsed[2].orig_path == 'old name.py'
    assert parsed[1].is_untracked


def test_scan_no_upstream_is_not_an_error(repo):
    state = scan(repo)
    assert state.has_upstream is False
    assert state.ahead == 0 and state.behind == 0


# --------------------------------------------------------------------------
# entropy and content scanning
# --------------------------------------------------------------------------


def test_shannon_entropy_ranks_random_above_repetitive():
    assert shannon_entropy('aaaaaaaaaaaaaaaa') < 1.0
    assert shannon_entropy('kJ8xQ2mZ9pL4vN7wR3tY6uI0oP5aS1dF') > 4.0  # shipit:allow
    assert shannon_entropy('') == 0.0


def test_aws_key_is_blocked(config):
    found = scan_content('key = AKIA2E0RTHISISFAKE01\n', 'app.py', config)  # shipit:allow
    assert any(f.severity == 'block' and 'aws-access-key-id' in f.code for f in found)


def test_private_key_header_is_blocked(config):
    found = scan_content('-----BEGIN RSA PRIVATE KEY-----\n', 'id_rsa', config)  # shipit:allow
    assert any(f.severity == 'block' for f in found)


def test_generic_api_key_assignment_is_blocked(config):
    line = "api_key = 'abcd1234efgh5678ijkl'\n"  # shipit:allow
    assert any(f.severity == 'block' for f in scan_content(line, 'settings.py', config))


def test_aws_key_must_be_exactly_twenty_chars(config):
    '''Guards the regex boundary: 21 chars is not an AWS key ID.'''
    line = 'k = AKIA2E0RTHISISFAKE0123\n'  # shipit:allow
    found = scan_content(line, 'app.py', config)
    assert not [f for f in found if 'aws-access-key-id' in f.code]


def test_generic_word_inside_a_real_key_is_not_allowlisted(config):
    '''Regression: substring-matching 'test' once allowed any key containing it.'''
    line = "api_key = 'sk_live_TESTa1b2c3d4e5f6g7h8'\n"  # shipit:allow
    found = scan_content(line, 'app.py', config)
    assert [f for f in found if f.severity == 'block'], 'a real key containing "test" must block'


def test_placeholder_values_are_allowlisted(config):
    found = scan_content("api_key = 'your-api-key-here'\n", 'settings.py', config)
    assert not [f for f in found if f.severity == 'block']


def test_env_example_is_allowlisted(config):
    line = 'AWS_SECRET_ACCESS_KEY=AKIA2E0RTHISISFAKE01\n'  # shipit:allow
    found = scan_content(line, '.env.example', config)
    assert not [f for f in found if f.severity == 'block']


def test_high_entropy_warns_but_does_not_block(config):
    '''A lockfile hash and a credential are indistinguishable by entropy alone.'''
    line = 'sha512-kJ8xQ2mZ9pL4vN7wR3tY6uI0oP5aS1dF6gH7jK8lM9n\n'  # shipit:allow
    found = scan_content(line, 'lock.json', config)
    assert not [f for f in found if f.severity == 'block']
    assert any(f.code == 'secret:high-entropy' for f in found)


def test_clean_source_produces_nothing(config):
    found = scan_content('def add(a: int, b: int) -> int:\n    return a + b\n', 'm.py', config)
    assert found == []


# --------------------------------------------------------------------------
# path classification
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    'path,expected',
    [
        ('.venv/lib/python3.9/site-packages/pip/x.py', True),
        ('node_modules/react/index.js', True),
        ('src/.DS_Store', True),
        ('src/app.py', False),
        ('venv_helper.py', False),  # must not match the 'venv/' directory rule
    ],
)
def test_junk_path_matching(config, path, expected):
    hit = path_hits(path, config['junk']['paths'])
    assert bool(hit) is expected


def test_private_paths_match_but_examples_do_not(config):
    assert path_hits('CLAUDE.md', config['private']['paths'])
    assert path_hits('master/resume.md', config['private']['paths'])
    assert '.env.example' in config['private']['allow']


# --------------------------------------------------------------------------
# preflight, end to end
# --------------------------------------------------------------------------


def test_clean_repo_reports_no_warnings(repo):
    run(repo, 'checkout', '-q', '-b', 'feature')
    report = preflight(repo)
    assert report['ok']
    assert report['counts']['block'] == 0
    assert report['counts']['warn'] == 0, [f['message'] for f in report['findings']]


def test_planted_secret_blocks_the_run(repo):
    (repo / 'config.py').write_text("AWS_KEY = 'AKIA2E0RTHISISFAKE01'\n")  # shipit:allow
    report = preflight(repo)
    assert report['blocked']
    assert not report['ok']
    assert any(f['severity'] == 'block' for f in report['findings'])


def test_tracked_venv_is_reported_and_collapsed(repo):
    '''The flask_image_splitter case: 1,892 files must not become 1,892 findings.'''
    venv = repo / '.venv' / 'lib'
    venv.mkdir(parents=True)
    for i in range(12):
        (venv / f'mod{i}.py').write_text('x = 1\n')
    run(repo, 'add', '-A')
    run(repo, 'commit', '-q', '-m', 'chore: oops')

    report = preflight(repo)
    junk = [f for f in report['findings'] if f['code'] == 'tracked:junk-or-private']
    assert len(junk) == 1, 'per-file findings should be collapsed into one'
    assert '12 tracked file(s)' in junk[0]['message']


def test_private_file_about_to_be_committed_warns(repo):
    (repo / 'CLAUDE.md').write_text('# agent instructions\n')
    report = preflight(repo)
    assert any(f['code'] == 'staged:private' for f in report['findings'])


def test_identity_mismatch_warns(repo):
    run(repo, 'config', 'user.name', 'Folade Akhibi')
    report = preflight(repo)
    codes = [f['code'] for f in report['findings']]
    assert 'identity:name' in codes


def test_default_branch_warns(repo_with_remote):
    report = preflight(repo_with_remote)
    assert any(f['code'] == 'branch:default' for f in report['findings'])


def test_default_branch_without_remote_does_not_warn(repo):
    '''No remote means no PR to open, so the advice does not apply.'''
    report = preflight(repo)
    assert not any(f['code'] == 'branch:default' for f in report['findings'])


def test_feature_branch_does_not_warn(repo):
    run(repo, 'checkout', '-q', '-b', 'demo-pages')
    report = preflight(repo)
    assert not any(f['code'].startswith('branch:') for f in report['findings'])


def test_large_file_warns(repo, config):
    limit = int(config['thresholds']['large_file_mb'] * 1024 * 1024)
    (repo / 'big.bin').write_bytes(b'\x01' * (limit + 2048))
    report = preflight(repo)
    assert any(f['code'] == 'size:large' for f in report['findings'])


# --------------------------------------------------------------------------
# attribution
# --------------------------------------------------------------------------


def test_session_trailer_is_not_attribution(repo, config):
    '''LESSONS.md: `Claude-Session:` is a URL trailer, not authorship.'''
    session = 'https://claude.ai/code/session_01NjXvTwHJFYoXk9mjJyvX9d'  # shipit:allow
    (repo / 'a.txt').write_text('a\n')
    run(repo, 'add', 'a.txt')
    run(repo, 'commit', '-q', '-m', f'feat: a\n\nClaude-Session: {session}')
    assert check_attribution(repo, config) == []


def test_real_coauthor_trailer_is_detected(repo, config):
    (repo / 'b.txt').write_text('b\n')
    run(repo, 'add', 'b.txt')
    run(
        repo,
        'commit',
        '-q',
        '-m',
        'feat: b\n\nCo-Authored-By: Claude <noreply@anthropic.com>',
    )
    findings = check_attribution(repo, config)
    assert findings and findings[0].code == 'attribution:claude'


def test_claude_in_author_field_is_detected(repo, config):
    (repo / 'c.txt').write_text('c\n')
    run(repo, 'add', 'c.txt')
    run(repo, '-c', 'user.name=Claude', 'commit', '-q', '-m', 'feat: c')
    findings = check_attribution(repo, config)
    assert findings and findings[0].code == 'attribution:claude'


# --------------------------------------------------------------------------
# group_changes
# --------------------------------------------------------------------------


def test_classify_buckets_paths():
    from group_changes import classify

    assert classify('pyproject.toml') == 'build'
    assert classify('tools/test_tools.py') == 'test'
    assert classify('src/api/handler.py') == 'source'
    assert classify('README.md') == 'docs'
    assert classify('logo.png') == 'asset'
    assert classify('.gitignore') == 'config'


def test_scope_skips_src_wrapper():
    from group_changes import scope_of

    assert scope_of('src/api/handler.py') == 'api'
    assert scope_of('tools/commit.py') == 'tools'
    assert scope_of('README.md') is None


def test_grouping_separates_source_docs_and_tests(repo):
    from group_changes import group_changes

    (repo / 'app').mkdir()
    (repo / 'app' / 'main.py').write_text('x = 1\n')
    (repo / 'tests').mkdir()
    (repo / 'tests' / 'test_main.py').write_text('def test_x(): pass\n')
    (repo / 'GUIDE.md').write_text('# guide\n')

    groups = group_changes(repo)
    kinds = [g.kind for g in groups]
    assert 'source' in kinds and 'test' in kinds and 'docs' in kinds
    assert len(groups) >= 3
    # ordering: source before test before docs
    assert kinds.index('source') < kinds.index('test') < kinds.index('docs')


def test_grouping_excludes_junk(repo):
    from group_changes import group_changes

    (repo / '.venv').mkdir()
    (repo / '.venv' / 'x.py').write_text('x = 1\n')
    (repo / 'real.py').write_text('y = 2\n')

    files = [f for g in group_changes(repo) for f in g.files]
    assert 'real.py' in files
    assert not any(f.startswith('.venv') for f in files)


# --------------------------------------------------------------------------
# commit
# --------------------------------------------------------------------------


def test_apply_spec_creates_one_commit_per_entry(repo):
    from commit import apply_spec

    (repo / 'a.py').write_text('a = 1\n')
    (repo / 'b.md').write_text('# b\n')

    before = int(run(repo, 'rev-list', '--count', 'HEAD').stdout.strip())
    applied = apply_spec(
        repo,
        [
            {'files': ['a.py'], 'message': 'feat: add a'},
            {'files': ['b.md'], 'message': 'docs: add b'},
        ],
    )
    after = int(run(repo, 'rev-list', '--count', 'HEAD').stdout.strip())

    assert len(applied) == 2
    assert after - before == 2
    subjects = run(repo, 'log', '-2', '--format=%s').stdout.split('\n')
    assert 'docs: add b' in subjects and 'feat: add a' in subjects


def test_commit_stages_only_named_files(repo):
    '''The point of atomic commits: an unnamed file stays uncommitted.'''
    from commit import apply_spec

    (repo / 'wanted.py').write_text('a = 1\n')
    (repo / 'unwanted.py').write_text('b = 2\n')

    apply_spec(repo, [{'files': ['wanted.py'], 'message': 'feat: wanted'}])

    committed = run(repo, 'show', '--name-only', '--format=', 'HEAD').stdout.split()
    assert committed == ['wanted.py']
    assert scan(repo).dirty_count == 1


def test_commit_refuses_a_planted_secret(repo):
    from commit import CommitRefused, apply_spec

    (repo / 'leak.py').write_text("AWS = 'AKIA2E0RTHISISFAKE01'\n")  # shipit:allow
    with pytest.raises(CommitRefused, match='secret'):
        apply_spec(repo, [{'files': ['leak.py'], 'message': 'feat: leak'}])
    # nothing was committed, and nothing was left staged
    assert scan(repo).dirty_count == 1


def test_commit_refuses_non_conventional_type(repo):
    from commit import CommitRefused, apply_spec

    (repo / 'a.py').write_text('a = 1\n')
    with pytest.raises(CommitRefused, match='conventional'):
        apply_spec(repo, [{'files': ['a.py'], 'message': 'added a thing'}])


def test_commit_refuses_overlong_subject(repo):
    from commit import CommitRefused, apply_spec

    (repo / 'a.py').write_text('a = 1\n')
    with pytest.raises(CommitRefused, match='subject'):
        apply_spec(repo, [{'files': ['a.py'], 'message': 'feat: ' + 'x' * 100}])


def test_commit_refuses_duplicate_file_across_entries(repo):
    from commit import CommitRefused, apply_spec

    (repo / 'a.py').write_text('a = 1\n')
    with pytest.raises(CommitRefused, match='appears in entries'):
        apply_spec(
            repo,
            [
                {'files': ['a.py'], 'message': 'feat: one'},
                {'files': ['a.py'], 'message': 'fix: two'},
            ],
        )


def test_session_trailer_stripped_when_disabled(repo, config):
    from commit import apply_spec

    assert config['commit']['session_trailer'] is False
    (repo / 'a.py').write_text('a = 1\n')
    apply_spec(
        repo,
        [{'files': ['a.py'], 'message': 'feat: a\n\nClaude-Session: https://claude.ai/code/x'}],
    )
    body = run(repo, 'log', '-1', '--format=%B').stdout
    assert 'Claude-Session' not in body


def test_commit_handles_deletions(repo):
    from commit import apply_spec

    (repo / 'README.md').unlink()
    apply_spec(repo, [{'files': ['README.md'], 'message': 'chore: drop readme'}])
    assert scan(repo).dirty_count == 0
    assert not (repo / 'README.md').exists()


def test_commit_handles_a_deletion_already_staged(repo):
    '''A file `git rm`'d before /shipit ever runs is already fully staged; `git add -A`
    has nothing left to reconcile and used to fail with "pathspec did not match any
    files".'''
    from commit import apply_spec

    (repo / 'old.md').write_text('# old\n')
    run(repo, 'add', 'old.md')
    run(repo, 'commit', '-q', '-m', 'chore: add old')
    run(repo, 'rm', '-q', 'old.md')

    apply_spec(repo, [{'files': ['old.md'], 'message': 'chore: drop old'}])

    assert scan(repo).dirty_count == 0
    assert not (repo / 'old.md').exists()


def test_commit_gives_only_a_generous_timeout(repo, monkeypatch):
    '''LESSONS.md: a 1,894-file untrack commit took ~21s against the default 15s
    git_timeout, timed out mid-`--only`, and left a stale index.lock. The `--only`
    commit call must ask for more than the default regardless of file count.'''
    import commit

    calls = []
    real_git = commit.git

    def spy(repo_, *args, **kwargs):
        calls.append((args, kwargs.get('timeout')))
        return real_git(repo_, *args, **kwargs)

    monkeypatch.setattr(commit, 'git', spy)

    (repo / 'a.py').write_text('a = 1\n')
    commit.apply_spec(repo, [{'files': ['a.py'], 'message': 'feat: a'}])

    only_calls = [t for args, t in calls if '--only' in args]
    assert only_calls and all(t == commit.COMMIT_TIMEOUT for t in only_calls)
    assert commit.COMMIT_TIMEOUT > load_config()['thresholds']['git_timeout']


def test_commit_handles_untracking_a_newly_ignored_file(repo):
    '''`git commit --only -- <path>`'s pathspec matching can't see an already-staged
    deletion when that same path is also freshly gitignored — a git quirk, not a shipit
    one — even though `git diff --cached` shows it staged. `untrack.py` followed by
    `commit.py` hits exactly this combination.'''
    from commit import apply_spec

    (repo / 'ghost.md').write_text('boo\n')
    run(repo, 'add', 'ghost.md')
    run(repo, 'commit', '-q', '-m', 'chore: add ghost')

    (repo / '.gitignore').write_text('ghost.md\n')
    run(repo, 'add', '.gitignore')
    run(repo, 'commit', '-q', '-m', 'chore: ignore ghost')

    run(repo, 'rm', '--cached', '-q', 'ghost.md')

    apply_spec(repo, [{'files': ['ghost.md'], 'message': 'chore: untrack ghost'}])

    assert scan(repo).dirty_count == 0
    assert (repo / 'ghost.md').exists()  # untracking never deletes from disk
    assert 'ghost.md' not in run(repo, 'ls-files').stdout


# --------------------------------------------------------------------------
# untrack
# --------------------------------------------------------------------------


def test_untrack_plan_is_read_only(repo):
    import untrack

    (repo / '.venv').mkdir()
    (repo / '.venv' / 'x.py').write_text('x = 1\n')
    run(repo, 'add', '-A')
    run(repo, 'commit', '-q', '-m', 'chore: oops')

    plan_ = untrack.plan(repo, rule='junk')
    assert '.venv/x.py' in plan_.files
    assert not plan_.applied
    # still tracked — planning changes nothing
    assert '.venv/x.py' in run(repo, 'ls-files').stdout


def test_untrack_removes_from_git_but_not_from_disk(repo):
    import untrack

    (repo / '.venv').mkdir()
    (repo / '.venv' / 'x.py').write_text('x = 1\n')
    run(repo, 'add', '-A')
    run(repo, 'commit', '-q', '-m', 'chore: oops')

    untrack.apply(untrack.plan(repo, rule='junk'))

    assert (repo / '.venv' / 'x.py').exists(), 'file must survive on disk'
    assert '.venv/x.py' not in run(repo, 'ls-files').stdout
    assert '.venv/' in (repo / '.gitignore').read_text()


def test_untrack_explicit_path(repo):
    import untrack

    (repo / 'CLAUDE.md').write_text('# agent\n')
    run(repo, 'add', 'CLAUDE.md')
    run(repo, 'commit', '-q', '-m', 'chore: add claude md')

    untrack.apply(untrack.plan(repo, explicit=['CLAUDE.md']))
    assert (repo / 'CLAUDE.md').exists()
    assert 'CLAUDE.md' not in run(repo, 'ls-files').stdout


def test_untrack_handles_many_files_in_one_call(repo):
    '''flask_image_splitter had 1,892 files — well past a single argv.'''
    import untrack

    venv = repo / '.venv' / 'lib'
    venv.mkdir(parents=True)
    for i in range(450):
        (venv / f'm{i}.py').write_text('x = 1\n')
    run(repo, 'add', '-A')
    run(repo, 'commit', '-q', '-m', 'chore: oops')

    result = untrack.apply(untrack.plan(repo, rule='junk'))
    assert result.removed == 450
    assert run(repo, 'ls-files').stdout.count('.venv') == 0


# --------------------------------------------------------------------------
# push — against a real bare remote on disk, no network
# --------------------------------------------------------------------------


@pytest.fixture
def repo_with_remote(repo, tmp_path):
    bare = tmp_path / 'origin.git'
    subprocess.run(['git', 'init', '-q', '--bare', str(bare)], check=True, capture_output=True)
    run(repo, 'remote', 'add', 'origin', str(bare))
    run(repo, 'push', '-q', '--set-upstream', 'origin', 'main')
    return repo


def test_push_is_noop_when_up_to_date(repo_with_remote):
    from push import push

    result = push(repo_with_remote)
    assert not result.pushed
    assert result.verified
    assert 'up to date' in result.message


def test_push_advances_and_verifies_the_remote(repo_with_remote):
    from push import push

    (repo_with_remote / 'a.py').write_text('a = 1\n')
    run(repo_with_remote, 'add', 'a.py')
    run(repo_with_remote, 'commit', '-q', '-m', 'feat: a')

    result = push(repo_with_remote)
    assert result.pushed and result.verified
    assert result.remote_sha == result.local_sha


def test_push_refuses_without_remote(repo):
    from push import PushRefused, push

    with pytest.raises(PushRefused, match='no origin remote'):
        push(repo)


def test_push_refuses_when_behind(repo_with_remote, tmp_path):
    '''Never force. Being behind means pull first.'''
    from push import PushRefused, push

    clone = tmp_path / 'clone'
    subprocess.run(
        ['git', 'clone', '-q', str(tmp_path / 'origin.git'), str(clone)],
        check=True,
        capture_output=True,
    )
    run(clone, 'config', 'user.name', CANONICAL_NAME)
    run(clone, 'config', 'user.email', CANONICAL_EMAIL)
    (clone / 'other.py').write_text('o = 1\n')
    run(clone, 'add', 'other.py')
    run(clone, 'commit', '-q', '-m', 'feat: other')
    run(clone, 'push', '-q', 'origin', 'main')

    run(repo_with_remote, 'fetch', '-q', 'origin')
    with pytest.raises(PushRefused, match='behind'):
        push(repo_with_remote)


def test_push_dry_run_does_not_move_remote(repo_with_remote):
    from push import push, remote_sha

    (repo_with_remote / 'a.py').write_text('a = 1\n')
    run(repo_with_remote, 'add', 'a.py')
    run(repo_with_remote, 'commit', '-q', '-m', 'feat: a')

    before = remote_sha(repo_with_remote, 'main')
    result = push(repo_with_remote, dry_run=True)
    assert not result.pushed
    assert remote_sha(repo_with_remote, 'main') == before


# --------------------------------------------------------------------------
# sweep — read-only fleet report
# --------------------------------------------------------------------------


@pytest.fixture
def fleet(tmp_path):
    '''Three repos under one root: clean, dirty, and one on an odd branch.'''
    root = tmp_path / 'projects'
    root.mkdir()
    for name in ('alpha', 'beta', 'gamma'):
        path = root / name
        path.mkdir()
        subprocess.run(['git', 'init', '-q', str(path)], check=True, capture_output=True)
        run(path, 'symbolic-ref', 'HEAD', 'refs/heads/main')
        run(path, 'config', 'user.name', CANONICAL_NAME)
        run(path, 'config', 'user.email', CANONICAL_EMAIL)
        run(path, 'config', 'core.excludesFile', '/dev/null')
        (path / 'README.md').write_text('# x\n')
        run(path, 'add', 'README.md')
        run(path, 'commit', '-q', '-m', 'chore: init')
    (root / 'beta' / 'dirty.py').write_text('x = 1\n')
    run(root / 'gamma', 'checkout', '-q', '-b', 'demo-pages')
    (root / 'not-a-repo').mkdir()
    return root


def test_find_repos_skips_non_repos(fleet):
    from sweep import find_repos

    names = {p.name for p in find_repos(fleet)}
    assert names == {'alpha', 'beta', 'gamma'}


def test_sweep_reports_dirty_and_branch(fleet):
    from sweep import sweep

    rows = {r.name: r for r in sweep(fleet)}
    assert rows['alpha'].dirty == 0
    assert rows['beta'].dirty == 1
    assert rows['gamma'].branch == 'demo-pages'
    assert not any('demo-pages' in i for i in rows['gamma'].issues)


def test_sweep_flags_missing_remote(fleet):
    from sweep import sweep

    rows = {r.name: r for r in sweep(fleet)}
    assert 'no remote' in rows['alpha'].issues


def test_sweep_does_not_modify_repos(fleet):
    '''Read-only means read-only.'''
    from sweep import sweep

    before = {
        p.name: run(p, 'rev-parse', 'HEAD').stdout.strip()
        for p in sorted(fleet.iterdir())
        if (p / '.git').exists()
    }
    dirty_before = run(fleet / 'beta', 'status', '--porcelain').stdout

    sweep(fleet)

    after = {
        p.name: run(p, 'rev-parse', 'HEAD').stdout.strip()
        for p in sorted(fleet.iterdir())
        if (p / '.git').exists()
    }
    assert before == after
    assert run(fleet / 'beta', 'status', '--porcelain').stdout == dirty_before


def test_render_produces_a_table(fleet):
    from sweep import render, sweep

    out = render(sweep(fleet))
    assert 'repo' in out and 'branch' in out
    assert 'needs attention' in out
    assert '3 repos' in out


def test_sweep_handles_empty_root(tmp_path):
    from sweep import render, sweep

    assert sweep(tmp_path) == []
    assert render([]) == 'no repositories found'


def test_scan_untracked_mode_is_selectable(repo):
    '''sweep uses 'normal' for speed; ship needs 'all' for real file paths.'''
    (repo / 'app').mkdir()
    (repo / 'app' / 'main.py').write_text('x = 1\n')

    all_paths = {c.path for c in scan(repo, untracked='all').changed}
    normal_paths = {c.path for c in scan(repo, untracked='normal').changed}

    assert all_paths == {'app/main.py'}
    assert normal_paths == {'app/'}


def test_deliverables_is_not_treated_as_private(config):
    '''demo-control-tower embeds deliverables/screenshots in its README.'''
    from common import glob_hits, path_hits

    path = 'deliverables/screenshots/01-overview.png'
    assert not path_hits(path, config['private']['paths'])
    assert not glob_hits(path, config['private']['globs'])


def test_unambiguous_junk_still_matches(config):
    '''Dropping deliverables/ must not have loosened the real rules.'''
    from common import path_hits

    assert path_hits('.venv/lib/x.py', config['junk']['paths'])
    assert path_hits('__pycache__/x.pyc', config['junk']['paths'])
    assert path_hits('CLAUDE.md', config['private']['paths'])


def test_untrack_handles_filenames_with_spaces(repo):
    '''NUL-separated pathspecs are what make odd filenames survive.'''
    import untrack

    (repo / '.venv').mkdir()
    (repo / '.venv' / 'a file with spaces.py').write_text('x = 1\n')
    (repo / '.venv' / "quote'name.py").write_text('y = 2\n')
    run(repo, 'add', '-A')
    run(repo, 'commit', '-q', '-m', 'chore: oops')

    result = untrack.apply(untrack.plan(repo, rule='junk'))
    assert result.removed == 2
    assert '.venv' not in run(repo, 'ls-files').stdout
    assert (repo / '.venv' / 'a file with spaces.py').exists()


def test_untrack_refuses_when_index_locked(repo):
    '''A stale lock must produce an actionable message, not git's raw complaint.'''
    import untrack
    from common import GitError

    (repo / '.venv').mkdir()
    (repo / '.venv' / 'x.py').write_text('x = 1\n')
    run(repo, 'add', '-A')
    run(repo, 'commit', '-q', '-m', 'chore: oops')

    (repo / '.git' / 'index.lock').write_text('')
    with pytest.raises(GitError, match='stale'):
        untrack.apply(untrack.plan(repo, rule='junk'))


def test_inline_marker_exempts_a_line(config):
    '''A scanner's own fixtures must be committable; the marker is per-line, not global.'''
    secret = 'AKIA' + '2E0RTHISISFAKE01'  # split so this line needs no marker
    marked = f"key = '{secret}'  # shipit:allow"
    unmarked = f"key = '{secret}'"
    assert scan_content(marked + '\n', 'app.py', config) == []
    assert [f for f in scan_content(unmarked + '\n', 'app.py', config) if f.severity == 'block']


def test_marker_does_not_exempt_the_next_line(config):
    '''Scope is one line — a marker must not shield the code beneath it.'''
    text = "safe = 1  # shipit:allow\nkey = 'AKIA2E0RTHISISFAKE01'\n"
    found = [f for f in scan_content(text, 'app.py', config) if f.severity == 'block']
    assert found and found[0].detail == 'line 2'


def test_scan_reports_branch_on_unborn_head(tmp_path):
    '''A repo with no commits still has a branch; rev-parse cannot see it.'''
    path = tmp_path / 'fresh'
    path.mkdir()
    subprocess.run(['git', 'init', '-q', str(path)], check=True, capture_output=True)
    run(path, 'symbolic-ref', 'HEAD', 'refs/heads/main')

    state = scan(path)
    assert state.is_repo
    assert state.branch == 'main'
    assert state.has_commits is False


def test_sweep_target_is_one_repo_when_inside_one(fleet):
    '''/sweep inside a project reports that project, not the fleet.'''
    from sweep import resolve_targets

    targets = resolve_targets(fleet / 'beta', load_config())
    assert [p.name for p in targets] == ['beta']


def test_sweep_target_is_the_fleet_from_a_container_dir(fleet):
    from sweep import resolve_targets

    targets = resolve_targets(fleet, load_config())
    assert {p.name for p in targets} == {'alpha', 'beta', 'gamma'}


def test_sweep_target_walks_up_from_a_subdirectory(fleet):
    '''Running it from tools/ inside a repo still means that repo.'''
    from sweep import resolve_targets

    inner = fleet / 'beta' / 'src' / 'deep'
    inner.mkdir(parents=True)
    targets = resolve_targets(inner, load_config())
    assert [p.name for p in targets] == ['beta']


def test_sweep_named_repo_scopes_to_it(fleet):
    from sweep import sweep

    rows = sweep(fleet / 'gamma')
    assert len(rows) == 1
    assert rows[0].name == 'gamma'


def test_sweep_target_empty_when_nothing_found(tmp_path):
    from sweep import resolve_targets

    empty = tmp_path / 'nowhere'
    empty.mkdir()
    assert resolve_targets(empty, load_config()) == []
