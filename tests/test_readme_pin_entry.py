"""The entry point and the action step: scripts/ci/readme_pin.py and action.yml run as processes.

`gh` is a double that answers only the endpoints a scenario models and fails on any
other call; these tests run the script (and the action's own step) as subprocesses
against it.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

from test_readme_pin import (ACTION, NEWEST_SHA, RELEASES_ENDPOINT, REPO, ROOT, SHAS,
                             _commits, _published, _readme)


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
