"""The README pin check's rules: scripts/ci/readme_pin.py driven in process.

These tests replace `_gh` or spy on `subprocess.run`; test_readme_pin_entry.py runs the
script and the action's own step as subprocesses against a `gh` double.
"""
import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ACTION = 'Example-Org/example-action'
REPO = 'owner/repo'
RELEASES_ENDPOINT = f'repos/{REPO}/releases?per_page=10'
NEWEST_SHA, PREVIOUS_SHA, OLDER_SHA, DRAFT_SHA, OLDEST_SHA = ('1' * 40, '2' * 40, '3' * 40,
                                                              '4' * 40, '5' * 40)
SHAS = {'v4.0.5': DRAFT_SHA, 'v4.0.4': NEWEST_SHA, 'v4.0.3': PREVIOUS_SHA,
        'v4.0.2': OLDER_SHA, 'v4.0.1': OLDEST_SHA}
RELEASES = ('v4.0.4', 'v4.0.3')


def _load():
    path = ROOT / 'scripts/ci/readme_pin.py'
    spec = importlib.util.spec_from_file_location('readme_pin', path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _readme(sha=NEWEST_SHA, tag='v4.0.4', indent='        ', action=ACTION):
    return f'```yaml\n{indent}uses: {action}@{sha} # {tag}\n```\n'


def _verdict(module, text, releases=RELEASES, resolve=None, action=ACTION):
    resolve = resolve or (lambda tag: SHAS[tag])
    return module.verdict(text, action, list(releases), resolve)


def _published(*tags):
    return [{'tag_name': tag, 'draft': False, 'prerelease': False} for tag in tags]


def test_the_newest_release_pinned_with_its_tag_passes():
    assert _verdict(_load(), _readme()) == (True, 'README.md pins v4.0.4')


def test_one_release_of_lag_is_accepted_and_two_are_not():
    module = _load()
    assert _verdict(module, _readme(PREVIOUS_SHA, 'v4.0.3')) == (True, 'README.md pins v4.0.3')
    for sha, tag in ((OLDER_SHA, 'v4.0.2'), ('9' * 40, 'v4.0.4')):
        assert _verdict(module, _readme(sha, tag)) == (
            False, f'README.md pins {sha}, but the newest release is v4.0.4 ({NEWEST_SHA})')


def test_the_comment_must_name_the_release_the_sha_belongs_to():
    module = _load()
    for sha, tag, shown, accepted in (
            (NEWEST_SHA, 'v4.0.3', "'# v4.0.3'", 'v4.0.4'),
            (NEWEST_SHA, '', "'#'", 'v4.0.4'),
            (NEWEST_SHA, 'v4.0.4 (latest)', "'# v4.0.4 (latest)'", 'v4.0.4'),
            (NEWEST_SHA, ' v4.0.4', "'#  v4.0.4'", 'v4.0.4'),
            (PREVIOUS_SHA, 'v4.0.4', "'# v4.0.4'", 'v4.0.3')):
        assert _verdict(module, _readme(sha, tag)) == (
            False, f'README.md pins {accepted} but its comment reads {shown}')


def test_a_second_pin_line_refuses_before_any_lookup():
    module = _load()
    resolved = []
    ok, message = module.verdict(_readme() + _readme(PREVIOUS_SHA, 'v4.0.3'), ACTION,
                                 list(RELEASES), lambda tag: resolved.append(tag) or SHAS[tag])
    assert (ok, message) == (
        False, f'expected exactly one "uses: {ACTION}@" line in README.md, found 2')
    assert resolved == []


def test_no_published_release_fails_closed():
    assert _verdict(_load(), _readme(), releases=()) == (
        False, 'no published release to compare the README pin with')


def test_the_pin_and_its_comment_are_read_off_the_line():
    module = _load()
    assert module.parse(_readme(), ACTION) == ((NEWEST_SHA, '# v4.0.4'), None)
    assert module.parse(_readme(indent=''), ACTION) == ((NEWEST_SHA, '# v4.0.4'), None)
    assert module.parse(f'uses: {ACTION}@{NEWEST_SHA}\n', ACTION) == ((NEWEST_SHA, ''), None)
    assert module.parse('nothing here\n', ACTION) == (
        None, f'expected exactly one "uses: {ACTION}@" line in README.md, found 0')


def test_the_line_and_its_comment_are_stripped_and_split_at_the_first_at_sign():
    module = _load()
    assert module.parse(f'\t uses: {ACTION}@{NEWEST_SHA}\t \n', ACTION) == (
        (NEWEST_SHA, ''), None)
    assert module.parse(f'uses: {ACTION}@{NEWEST_SHA}   # v4.0.4 \n', ACTION) == (
        (NEWEST_SHA, '# v4.0.4'), None)
    assert module.parse(f'uses: {ACTION}@{NEWEST_SHA} # v4.0.4 (a@b.example)\n', ACTION) == (
        (NEWEST_SHA, '# v4.0.4 (a@b.example)'), None)


def test_the_action_argument_picks_the_pin_line():
    module = _load()
    other = 'Other-Org/other-action'
    assert module.parse(_readme(action=other), ACTION)[1].endswith('found 0')
    assert module.parse(_readme(action=other), other) == ((NEWEST_SHA, '# v4.0.4'), None)
    assert module.parse(_readme(action=ACTION + '-x'), ACTION)[1].endswith('found 0')


class _Gh:
    """The in-process replacement for `_gh`: models two endpoints, fails on any other."""

    def __init__(self, releases):
        self.releases, self.calls = releases, []

    def __call__(self, endpoint):
        self.calls.append(endpoint)
        if endpoint == RELEASES_ENDPOINT:
            return self.releases
        prefix = f'repos/{REPO}/commits/'
        assert endpoint.startswith(prefix), f'unmodelled gh call {endpoint}'
        return {'sha': SHAS[endpoint[len(prefix):]]}


def _drive(tmp_path, monkeypatch, text, releases, action: str | None = ACTION,
           repository: str | None = REPO):
    """main() with README_PIN_ACTION and GITHUB_REPOSITORY as given, None unsetting."""
    module = _load()
    (tmp_path / 'README.md').write_text(text, encoding='utf-8')
    for name, value in (('README_PIN_ACTION', action), ('GITHUB_REPOSITORY', repository)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    monkeypatch.setenv('GITHUB_WORKSPACE', str(tmp_path))
    gh = _Gh(releases)
    monkeypatch.setattr(module, '_gh', gh)
    return module.main(), gh.calls


def _commits(*tags):
    return [f'repos/{REPO}/commits/{tag}' for tag in tags]


def test_main_passes_a_current_pin_and_fails_a_stale_one(tmp_path, monkeypatch, capsys):
    code, calls = _drive(tmp_path, monkeypatch, _readme(), _published('v4.0.4'))
    assert code == 0 and calls == [RELEASES_ENDPOINT, *_commits('v4.0.4')]
    assert capsys.readouterr() == ('README.md pins v4.0.4\n', '')
    code, calls = _drive(tmp_path, monkeypatch, _readme(OLDER_SHA, 'v4.0.2'),
                         _published('v4.0.4', 'v4.0.3', 'v4.0.2'))
    assert code == 1
    assert capsys.readouterr() == (
        '', f'README.md pins {OLDER_SHA}, but the newest release is v4.0.4 ({NEWEST_SHA})\n')


def test_main_resolves_each_tag_at_most_once(tmp_path, monkeypatch):
    _, calls = _drive(tmp_path, monkeypatch, _readme('9' * 40, 'v4.0.4'),
                      _published('v4.0.4', 'v4.0.3'))
    assert calls == [RELEASES_ENDPOINT, *_commits('v4.0.4', 'v4.0.3')]


def test_main_reads_only_the_two_newest_releases(tmp_path, monkeypatch):
    releases = _published('v4.0.4', 'v4.0.3', 'v4.0.2')
    code, calls = _drive(tmp_path, monkeypatch, _readme(PREVIOUS_SHA, 'v4.0.3'), releases)
    assert code == 0 and calls == [RELEASES_ENDPOINT, *_commits('v4.0.4', 'v4.0.3')]
    code, calls = _drive(tmp_path, monkeypatch, _readme(OLDER_SHA, 'v4.0.2'), releases)
    assert code == 1 and calls == [RELEASES_ENDPOINT, *_commits('v4.0.4', 'v4.0.3')]


def test_main_does_not_count_a_draft_or_prerelease_as_newest(tmp_path, monkeypatch, capsys):
    draft = {'tag_name': 'v4.0.5', 'draft': True, 'prerelease': False}
    prerelease = {'tag_name': 'v4.0.5', 'draft': False, 'prerelease': True}
    for unpublished in (draft, prerelease):
        code, calls = _drive(tmp_path, monkeypatch, _readme(DRAFT_SHA, 'v4.0.5'),
                             [unpublished, *_published('v4.0.4', 'v4.0.3')])
        assert code == 1 and calls == [RELEASES_ENDPOINT, *_commits('v4.0.4', 'v4.0.3')]
        assert capsys.readouterr().err == (
            f'README.md pins {DRAFT_SHA}, but the newest release is v4.0.4 ({NEWEST_SHA})\n')
    # Filtered before the cut: two unpublished entries do not use up the two slots.
    code, calls = _drive(tmp_path, monkeypatch, _readme(PREVIOUS_SHA, 'v4.0.3'),
                         [draft, prerelease, *_published('v4.0.3', 'v4.0.2', 'v4.0.1')])
    assert code == 0 and calls == [RELEASES_ENDPOINT, *_commits('v4.0.3')]


def test_main_takes_the_api_order_not_a_version_order(tmp_path, monkeypatch):
    code, calls = _drive(tmp_path, monkeypatch, _readme(OLDER_SHA, 'v4.0.2'),
                         _published('v4.0.2', 'v4.0.4', 'v4.0.3'))
    assert code == 0 and calls == [RELEASES_ENDPOINT, *_commits('v4.0.2')]


def test_main_refuses_without_a_repository_and_reads_nothing(tmp_path, monkeypatch, capsys):
    code, calls = _drive(tmp_path, monkeypatch, _readme(), _published('v4.0.4'),
                         repository=None)
    assert code == 1 and calls == []
    assert capsys.readouterr() == ('', 'GITHUB_REPOSITORY is unset\n')
    code, calls = _drive(tmp_path, monkeypatch, _readme(), _published('v4.0.4'), repository='')
    assert code == 1 and calls == []


def test_main_refuses_an_empty_action_and_reads_nothing(tmp_path, monkeypatch, capsys):
    for action in (None, ''):
        code, calls = _drive(tmp_path, monkeypatch, _readme(), _published('v4.0.4'),
                             action=action)
        assert code == 1 and calls == []
        assert capsys.readouterr() == ('', 'the action input is empty\n')


def test_the_action_input_reaches_the_matcher(tmp_path, monkeypatch, capsys):
    other = 'Other-Org/other-action'
    code, calls = _drive(tmp_path, monkeypatch, _readme(action=other), _published('v4.0.4'))
    assert code == 1 and not [call for call in calls if '/commits/' in call]
    assert capsys.readouterr().err == (
        f'expected exactly one "uses: {ACTION}@" line in README.md, found 0\n')
    code, _ = _drive(tmp_path, monkeypatch, _readme(action=other), _published('v4.0.4'),
                     action=other)
    assert code == 0 and capsys.readouterr().out == 'README.md pins v4.0.4\n'


def test_main_reads_the_workspace_readme_not_the_working_directory(
        tmp_path, monkeypatch, capsys):
    decoy = tmp_path / 'cwd'
    decoy.mkdir()
    (decoy / 'README.md').write_text(_readme(OLDER_SHA, 'v4.0.2'), encoding='utf-8')
    monkeypatch.chdir(decoy)
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    code, _ = _drive(workspace, monkeypatch, _readme(), _published('v4.0.4'))
    assert code == 0 and capsys.readouterr().out == 'README.md pins v4.0.4\n'
    monkeypatch.delenv('GITHUB_WORKSPACE')
    module = _load()
    monkeypatch.setattr(module, '_gh', _Gh(_published('v4.0.4')))
    assert module.main() == 1 and OLDER_SHA in capsys.readouterr().err


def test_a_missing_readme_is_a_refusal_naming_the_read(tmp_path, monkeypatch, capsys):
    module = _load()
    monkeypatch.setenv('README_PIN_ACTION', ACTION)
    monkeypatch.setenv('GITHUB_REPOSITORY', REPO)
    monkeypatch.setenv('GITHUB_WORKSPACE', str(tmp_path))
    monkeypatch.setattr(module, '_gh', _Gh(_published('v4.0.4')))
    assert module.main() == 1
    with pytest.raises(OSError) as missing:
        (tmp_path / 'README.md').read_text(encoding='utf-8')
    assert capsys.readouterr().err == f'cannot read README.md: {missing.value}\n'
    (tmp_path / 'README.md').write_bytes(b'\xff\xfe uses: x@y\n')
    with pytest.raises(UnicodeDecodeError) as undecodable:
        (tmp_path / 'README.md').read_text(encoding='utf-8')
    assert module.main() == 1
    assert capsys.readouterr().err == f'cannot read README.md: {undecodable.value}\n'


def _gh_spy(monkeypatch, module, behaviour):
    """Record every subprocess.run the script makes and every sleep; `behaviour` answers a run."""
    seen, slept = [], []

    def run(command, **options):
        seen.append((command, options))
        return behaviour(command)

    monkeypatch.setattr(module.subprocess, 'run', run)
    monkeypatch.setattr(module.time, 'sleep', slept.append)
    return seen, slept


def test_gh_is_called_with_the_api_endpoint_and_a_60_second_timeout(monkeypatch):
    module = _load()
    seen, slept = _gh_spy(monkeypatch, module, lambda command: subprocess.CompletedProcess(
        command, 0, stdout='{"sha": "abc"}', stderr=''))
    assert module._gh('repos/o/r/commits/v1') == {'sha': 'abc'}
    assert len(seen) == 1 and slept == []
    command, options = seen[0]
    assert command == ['gh', 'api', 'repos/o/r/commits/v1']
    assert options['timeout'] == 60 and options['capture_output'] and options['text']


HANG, OK, BAD_GATEWAY = None, (0, '{"sha": "abc"}'), (1, 'gh: Server Error (HTTP 502)\n')
TIMED_OUT = "Command '['gh', 'api', 'repos/o/r/commits/v1']' timed out after 60 seconds"


@pytest.mark.parametrize('answers, slept, error', [
    ([BAD_GATEWAY, OK], [5], None),
    ([(1, 'gh: API rate limit exceeded (HTTP 429)'), HANG, OK], [5, 10], None),
    ([(1, 'gh: Server Error (HTTP 500)'), (1, 'gh: HTTP 503'), (1, ' gh: HTTP 504\n')], [5, 10],
     'gh: HTTP 504 (3 attempts)'),
    ([HANG] * 3, [5, 10], f'{TIMED_OUT} (3 attempts)'),
    ([BAD_GATEWAY, (1, 'gh: Not Found (HTTP 404)')], [5], 'gh: Not Found (HTTP 404) (2 attempts)'),
    ([(1, ' gh: Validation Failed (HTTP 422)\n')], [], 'gh: Validation Failed (HTTP 422)'),
    ([(1, 'gh: Not Found (HTTP 404)')], [], 'gh: Not Found (HTTP 404)')])
def test_gh_retries_only_a_5xx_a_429_or_a_timeout_twice_and_counts_its_attempts(
        monkeypatch, answers, slept, error):
    module = _load()
    queue = iter(answers)

    def answer(command):
        code, output = next(queue) or (None, '')
        if code is None:
            raise subprocess.TimeoutExpired(command, 60)
        return subprocess.CompletedProcess(command, code, output * (code == 0), output * code)

    seen, sleeps = _gh_spy(monkeypatch, module, answer)
    try:
        outcome = module._gh('repos/o/r/commits/v1')
    except SystemExit as stopped:
        outcome = str(stopped)
    expected = f'cannot read repos/o/r/commits/v1: {error}' if error else {'sha': 'abc'}
    assert (outcome, len(seen), sleeps) == (expected, len(answers), slept)


def test_a_missing_gh_is_a_refusal_naming_the_endpoint_without_a_retry(monkeypatch, tmp_path):
    module, slept = _load(), []
    monkeypatch.setattr(module.time, 'sleep', slept.append)
    monkeypatch.setenv('PATH', str(tmp_path))
    with pytest.raises(SystemExit) as stopped:
        module._gh('repos/o/r/releases')
    assert str(stopped.value).startswith('cannot read repos/o/r/releases: ')
    assert 'attempts' not in str(stopped.value) and slept == []
