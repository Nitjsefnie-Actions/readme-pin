"""The README pin check: scripts/ci/readme_pin.py and the action.yml step that runs it.

`gh` is a double that answers only the endpoints a scenario models and fails on any
other call; the entry-point tests run the script (and the action's own step) as
subprocesses against it, the in-process tests replace `_gh`.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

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


_DOUBLE = """import json, os, sys
scenario = json.loads(@SCENARIO@)
argv = sys.argv[1:]
answer = scenario.get(argv[1]) if len(argv) == 2 and argv[0] == "api" else None
with open(@LOG@, "a", encoding="utf-8") as calls:
    calls.write(json.dumps({"argv": argv, "token": os.environ.get("GH_TOKEN"),
                            "modelled": answer is not None}) + "\\n")
if answer is None:
    sys.exit("gh double: unmodelled call " + " ".join(argv))
if "fail" in answer:
    sys.stderr.write(answer["fail"])
    sys.exit(1)
sys.stdout.write(json.dumps(answer["stdout"]))
"""

# Windows creates no process from an extensionless script named `gh`, so the double is reached
# by the interpreter the suite runs on: this launcher sends the script's `gh ...` calls to it
# and then runs the script as `__main__`, with its own environment and argv untouched.
_LAUNCHER = """import runpy, subprocess, sys
real = subprocess.run


def run(command, **options):
    assert command[0] == "gh", command
    return real([sys.executable, @DOUBLE@, *command[1:]], **options)


subprocess.run = run
script = sys.argv[1]
sys.argv = [script]
runpy.run_path(script, run_name="__main__")
"""


def _install_gh(tmp_path, scenario):
    """A `gh` that answers only {endpoint: stdout-json} or {endpoint: fail-text} entries.

    Returns (launcher, log): the launcher is run by the interpreter with the script's path.
    """
    log = tmp_path / 'gh-calls.jsonl'
    double = tmp_path / 'gh_double.py'
    launcher = tmp_path / 'launcher.py'
    double.write_text(_DOUBLE.replace('@SCENARIO@', repr(json.dumps(scenario)))
                      .replace('@LOG@', repr(str(log))), encoding='utf-8', newline='\n')
    launcher.write_text(_LAUNCHER.replace('@DOUBLE@', repr(str(double))),
                        encoding='utf-8', newline='\n')
    return launcher, log


def _calls(log):
    """The recorded gh calls; every one of them was modelled."""
    if not log.exists():
        return []
    entries = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
    assert all(entry['modelled'] for entry in entries), entries
    return entries


def _scenario(releases, fail=None):
    answers = {RELEASES_ENDPOINT: {'stdout': releases}}
    for tag, sha in SHAS.items():
        answers[f'repos/{REPO}/commits/{tag}'] = {'stdout': {'sha': sha}}
    for endpoint, text in (fail or {}).items():
        answers[endpoint] = {'fail': text}
    return answers


def _workspace(tmp_path, text, releases, fail=None):
    """A workspace holding README.md and the gh double; (workspace, launcher, call log)."""
    workspace = tmp_path / 'workspace'
    workspace.mkdir(parents=True)
    launcher, log = _install_gh(tmp_path, _scenario(releases, fail))
    (workspace / 'README.md').write_text(text, encoding='utf-8', newline='\n')
    return workspace, launcher, log


def _environment(**changes):
    """The test run's environment without the variables the action reads, plus `changes`."""
    ambient = ('GH_TOKEN', 'GITHUB_REPOSITORY', 'GITHUB_WORKSPACE', 'README_PIN_ACTION')
    env = {name: value for name, value in os.environ.items() if name not in ambient}
    env.update(changes)
    return {name: value for name, value in env.items() if value is not None}


def _step(tmp_path, text, releases, *, fail=None, **overrides):
    """The script as a subprocess against the gh double; (result, calls)."""
    workspace, launcher, log = _workspace(tmp_path, text, releases, fail)
    env = _environment(**{'GH_TOKEN': 'token-1', 'README_PIN_ACTION': ACTION,
                          'GITHUB_REPOSITORY': REPO, 'GITHUB_WORKSPACE': str(workspace),
                          **overrides})
    done = subprocess.run([sys.executable, str(launcher), str(ROOT / 'scripts/ci/readme_pin.py')],
                          env=env, cwd=tmp_path, capture_output=True, text=True, timeout=60)
    return done, _calls(log)


def test_the_script_passes_a_current_pin_and_hands_gh_the_token(tmp_path):
    done, calls = _step(tmp_path, _readme(), _published('v4.0.4', 'v4.0.3'))
    assert (done.returncode, done.stdout, done.stderr) == (0, 'README.md pins v4.0.4\n', '')
    assert [entry['argv'] for entry in calls] == [
        ['api', RELEASES_ENDPOINT], ['api', f'repos/{REPO}/commits/v4.0.4']]
    assert {entry['token'] for entry in calls} == {'token-1'}


def test_the_script_asks_for_each_stale_tag_once(tmp_path):
    done, calls = _step(tmp_path, _readme('9' * 40), _published('v4.0.4', 'v4.0.3', 'v4.0.2'))
    assert done.returncode == 1 and done.stdout == ''
    assert done.stderr == (
        f'README.md pins {"9" * 40}, but the newest release is v4.0.4 ({NEWEST_SHA})\n')
    assert [entry['argv'][1] for entry in calls] == [
        RELEASES_ENDPOINT, *_commits('v4.0.4', 'v4.0.3')]


def test_the_script_names_the_endpoint_gh_could_not_read(tmp_path):
    done, calls = _step(tmp_path, _readme(), _published('v4.0.4'),
                        fail={RELEASES_ENDPOINT: 'gh: HTTP 403 \n'})
    assert (done.returncode, done.stdout) == (1, '')
    assert done.stderr == f'cannot read {RELEASES_ENDPOINT}: gh: HTTP 403\n'
    assert len(calls) == 1
    commit = f'repos/{REPO}/commits/v4.0.4'
    done, calls = _step(tmp_path / 'again', _readme(), _published('v4.0.4'),
                        fail={commit: 'gh: Not Found\n'})
    assert done.returncode == 1 and done.stderr == f'cannot read {commit}: gh: Not Found\n'
    assert len(calls) == 2


def test_the_script_refuses_without_a_repository_and_calls_nothing(tmp_path):
    done, calls = _step(tmp_path, _readme(), _published('v4.0.4'), GITHUB_REPOSITORY=None)
    assert (done.returncode, done.stdout, done.stderr) == (1, '', 'GITHUB_REPOSITORY is unset\n')
    assert calls == []


def test_the_script_refuses_an_empty_action_and_calls_nothing(tmp_path):
    done, calls = _step(tmp_path, _readme(), _published('v4.0.4'), README_PIN_ACTION='')
    assert (done.returncode, done.stdout, done.stderr) == (1, '', 'the action input is empty\n')
    assert calls == []


def _gh_spy(monkeypatch, module, behaviour):
    """Record every subprocess.run the script makes; `behaviour` answers it."""
    seen = []

    def run(command, **options):
        seen.append((command, options))
        return behaviour(command)

    monkeypatch.setattr(module.subprocess, 'run', run)
    return seen


def test_gh_is_called_with_the_api_endpoint_and_a_60_second_timeout(monkeypatch):
    module = _load()
    seen = _gh_spy(monkeypatch, module, lambda command: subprocess.CompletedProcess(
        command, 0, stdout='{"sha": "abc"}', stderr=''))
    assert module._gh('repos/o/r/commits/v1') == {'sha': 'abc'}
    assert len(seen) == 1
    command, options = seen[0]
    assert command == ['gh', 'api', 'repos/o/r/commits/v1']
    assert options['timeout'] == 60 and options['capture_output'] and options['text']


def test_a_gh_that_exits_nonzero_is_a_refusal_carrying_its_stripped_stderr(monkeypatch):
    module = _load()
    _gh_spy(monkeypatch, module, lambda command: subprocess.CompletedProcess(
        command, 1, stdout='', stderr=' gh: HTTP 404\n'))
    with pytest.raises(SystemExit) as stopped:
        module._gh('repos/o/r/commits/v1')
    assert str(stopped.value) == 'cannot read repos/o/r/commits/v1: gh: HTTP 404'


def test_a_gh_that_hangs_or_is_missing_is_a_refusal_naming_the_endpoint(monkeypatch, tmp_path):
    module = _load()

    def hang(command):
        raise subprocess.TimeoutExpired(command, 60)

    _gh_spy(monkeypatch, module, hang)
    with pytest.raises(SystemExit) as stopped:
        module._gh('repos/o/r/releases')
    assert str(stopped.value).startswith('cannot read repos/o/r/releases: ')
    assert 'timed out after 60' in str(stopped.value)
    monkeypatch.undo()
    monkeypatch.setenv('PATH', str(tmp_path))
    with pytest.raises(SystemExit) as stopped:
        module._gh('repos/o/r/releases')
    assert str(stopped.value).startswith('cannot read repos/o/r/releases: ')


def _action_yml():
    return yaml.safe_load((ROOT / 'action.yml').read_text(encoding='utf-8'))


def _resolved(text, values):
    """`${{ name }}` expressions of action.yml replaced; a name the test cannot supply raises."""
    return re.sub(r'\$\{\{(.*?)\}\}', lambda found: values[found.group(1).strip()], text)


def _action_bash():
    """The bash `shell: bash` means: Git for Windows' on Windows, never System32's WSL stub."""
    if os.name != 'nt':
        bash = shutil.which('bash')
        if bash is None:
            raise RuntimeError('Bash was not found on PATH for action tests')
        return bash
    roots = []
    git = shutil.which('git.exe')
    if git is not None:
        directory = Path(git).resolve().parent
        if directory.name.casefold() in ('cmd', 'bin'):
            root = directory.parent
            if root.name.casefold() in ('mingw32', 'mingw64'):
                root = root.parent
            roots.append(root)
    for key in ('ProgramFiles', 'ProgramW6432', 'ProgramFiles(x86)'):
        if os.environ.get(key):
            roots.append(Path(os.environ[key]) / 'Git')
    if os.environ.get('LOCALAPPDATA'):
        roots.append(Path(os.environ['LOCALAPPDATA']) / 'Programs' / 'Git')
    for root in roots:
        for relative in ('bin/bash.exe', 'usr/bin/bash.exe'):
            if (root / relative).is_file():
                return str(root / relative)
    raise RuntimeError('Git for Windows Bash was not found; install it for action tests')


def _run_action_step(tmp_path, action_input, readme, releases):
    """action.yml's own step, its expressions resolved, run by bash against the gh double."""
    [step] = _action_yml()['runs']['steps']
    workspace, launcher, log = _workspace(tmp_path, readme, releases)
    values = {'inputs.action': action_input, 'inputs.github-token': 'token-2',
              'github.action_path': str(ROOT), 'github.repository': REPO,
              'github.token': 'unused'}
    env = _environment(GITHUB_REPOSITORY=REPO, GITHUB_WORKSPACE=str(workspace),
                       **{name: _resolved(value, values) for name, value in step['env'].items()})
    assert step['shell'] == 'bash'
    # The interpreter's name varies by OS; the step's paths and arguments are under test.
    run = _resolved(step['run'], values).replace(
        'python3', f'"{Path(sys.executable).as_posix()}" "{launcher.as_posix()}"', 1)
    done = subprocess.run([_action_bash(), '-c', run], env=env, cwd=tmp_path,
                          capture_output=True, text=True, timeout=60)
    return done, _calls(log)


def test_the_action_step_wires_its_inputs_to_the_script(tmp_path):
    done, calls = _run_action_step(tmp_path, ACTION, _readme(), _published('v4.0.4'))
    assert (done.returncode, done.stdout, done.stderr) == (0, 'README.md pins v4.0.4\n', '')
    assert {entry['token'] for entry in calls} == {'token-2'}
    done, _ = _run_action_step(tmp_path / 'other', 'Other-Org/other-action', _readme(),
                               _published('v4.0.4'))
    assert done.returncode == 1
    assert 'uses: Other-Org/other-action@' in done.stderr and done.stderr.endswith('found 0\n')


def test_the_action_step_refuses_an_empty_action_input(tmp_path):
    done, calls = _run_action_step(tmp_path, '', _readme(), _published('v4.0.4'))
    assert (done.returncode, done.stderr) == (1, 'the action input is empty\n')
    assert calls == []


def test_the_action_declares_its_two_inputs_with_their_defaults():
    inputs = _action_yml()['inputs']
    assert set(inputs) == {'action', 'github-token'}
    assert inputs['action']['default'] == '${{ github.repository }}'
    assert inputs['github-token']['default'] == '${{ github.token }}'
    assert all(declared['description'] for declared in inputs.values())
    assert _action_yml()['runs']['using'] == 'composite'


def test_every_environment_variable_the_action_sets_carries_the_repository_prefix():
    [step] = _action_yml()['runs']['steps']
    # GH_TOKEN is the one gh itself defines and reads.
    assert sorted(name for name in step['env'] if not name.startswith('README_PIN_')) == [
        'GH_TOKEN']
