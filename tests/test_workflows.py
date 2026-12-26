"""CI audits the action and its commit scopes, and holds every workflow to the invariants."""
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / '.github/workflows').glob('*.yml'))
# An expression that reads no context, status or file has the same value on every run.
VARIES = re.compile(r'[a-z_][\w-]*\s*[.[]|\b(always|cancelled|failure|success|hashfiles)\s*\(')


def _load(path):
    return yaml.load(path.read_text(encoding='utf-8'), Loader=yaml.BaseLoader)


def _workflow(name):
    path = ROOT / '.github/workflows' / name
    assert path.is_file(), f'missing workflow: {name}'
    return _load(path)


def _named_run(steps, name):
    runs = [step['run'] for step in steps if step.get('name') == name]
    assert len(runs) == 1, f'expected exactly one step named {name!r}'
    return runs[0]


def _jobs():
    assert len(WORKFLOWS) > 10, WORKFLOWS
    workflows = [(path.name, _load(path)) for path in WORKFLOWS]
    return [(name, job_id, job, 'permissions' in workflow) for name, workflow in workflows
            for job_id, job in workflow['jobs'].items()]


def test_workflow_audit_includes_composite_metadata(tmp):
    del tmp
    workflow = _workflow('actionlint.yml')
    assert workflow['permissions'] == {'contents': 'read'}
    assert workflow['on']['push'] == {'branches': ['main']}
    steps = workflow['jobs']['actionlint']['steps']
    # The ported checks follow setup-python directly, on the interpreter it
    # put on PATH; a stale, mis-scoped head never pays for the installs.
    setup = next(index for index, step in enumerate(steps)
                 if step.get('uses', '').startswith('actions/setup-python@'))
    checks = ['Check no tracked file carries a merge-conflict marker',
              'Refuse a commit whose scope names a workflow outside the ci type']
    ported = steps[setup + 1:setup + 3]
    assert [step.get('name') for step in ported] == checks, 'must follow setup-python directly'
    assert [set(s) for s in ported] == [{'name', 'run'}, {'name', 'uses'}]
    marker = ported[0]['run']
    assert "git grep -nI -E '^(<{7}( |$)|>{7}( |$)|={7}$)' -- ." in marker
    assert '${{' not in marker
    assert ported[1]['uses'].split('@')[0] == 'Nitjsefnie-Actions/commit-scopes'

    actionlint_run = _named_run(steps, 'actionlint')
    assert ('./actionlint -color .github/workflows/*.yml '
            '"$RUNNER_TEMP/readme-pin-action-workflow.yml"') in actionlint_run, (
        'the audit must read the generated wrapper, not only the workflows')
    assert "python - <<'PYTHON'" in actionlint_run, 'generate the wrapper in the step'
    assert 'zizmor --no-progress action.yml .github/workflows/' in _named_run(steps, 'zizmor')
    workflow = _workflow('readme-pin.yml')
    on = workflow['on'] if isinstance(workflow['on'], dict) else {}
    assert on.get('push') == {'branches': ['main']}, 'push must be filtered to main'
    assert on.get('pull_request') in ('', {}), 'pull_request must be a trigger with no filter'
    assert 'workflow_dispatch' in on, 'workflow_dispatch must be a trigger'
    step = workflow['jobs']['readme-pin']['steps'][-1]
    local = next(s for s in steps if s.get('uses') == '$/')
    assert step['uses'].split('@')[0] == step['with']['action'] == local['with']['action']


# Runs the step's own generation code against the real action.yml, so no
# hand-kept copy of the lint input can drift.
def test_the_generated_wrapper_mirrors_the_composite_action(tmp):
    step = _named_run(_workflow('actionlint.yml')['jobs']['actionlint']['steps'], 'actionlint')
    heredoc = step.split("python - <<'PYTHON'\n", 1)[1].split('\nPYTHON\n', 1)[0]
    staging, wrapper_dir = Path(tmp) / 'stage', Path(tmp) / 'runner-temp'
    staging.mkdir()
    (staging / 'action.yml').write_bytes((ROOT / 'action.yml').read_bytes())
    wrapper_dir.mkdir()
    environment = {**os.environ, 'RUNNER_TEMP': str(wrapper_dir)}
    subprocess.run([sys.executable, '-c', heredoc], cwd=staging,
                   env=environment, check=True, capture_output=True, text=True)
    action = _load(staging / 'action.yml')
    wrapper = _load(wrapper_dir / 'readme-pin-action-workflow.yml')
    inputs = {name: {'description': spec['description'], 'type': 'string'}
              for name, spec in action.get('inputs', {}).items()}
    assert wrapper['on'] == {'workflow_dispatch': {'inputs': inputs}}
    assert wrapper['permissions'] == {}
    assert wrapper['jobs']['action']['runs-on'] == 'ubuntu-latest'
    assert wrapper['jobs']['action']['steps'] == action['runs']['steps'], (
        'actionlint must read the composite steps verbatim, not a retyped copy')


def test_the_action_and_its_script_are_shipped(tmp):
    del tmp
    ignore = (ROOT / '.gitignore').read_text(encoding='utf-8').splitlines()
    assert ignore[0] == '*'
    for name in ('action.yml', 'scripts/ci/readme_pin.py', 'tests/test_readme_pin.py',
                 '.github/workflows/readme-pin.yml'):
        assert (ROOT / name).is_file(), f'missing: {name}'
        assert f'!{name}' in ignore, f'{name} must be shipped'


def test_every_job_declares_permissions_and_timeout_and_enforces_failures(tmp):
    del tmp
    assert not any(map(VARIES.search, ('!true', 'false && true', '0', '${{ !false }}')))
    for name, job_id, job, workflow_permissions in _jobs():
        assert workflow_permissions or 'permissions' in job, (
            f'{name}: job {job_id} inherits the default token')
        assert job.get('timeout-minutes'), f'{name}: job {job_id} has no timeout-minutes'
        for index, gate in enumerate((job, *job.get('steps', []))):
            for key, harmless in (('if', 'true'), ('continue-on-error', 'false')):
                value = re.sub(r"'[^']*'", "''", gate.get(key, harmless).lower())
                assert value == harmless or VARIES.search(value), (name, job_id, index, key, value)


def test_every_action_is_pinned_by_one_full_commit_sha(tmp):
    del tmp
    revisions = {}
    actions = [(name, step['uses']) for name, _, job, _ in _jobs()
               for step in job.get('steps', []) if step.get('uses', '$/') != '$/']
    for name, uses in actions:
        match = re.fullmatch(r'([\w.-]+/[\w.-]+)(/[\w./-]+)?@([0-9a-f]{40})', uses)
        assert match, f'{name}: {uses} is not pinned by a full commit SHA'
        revisions.setdefault(match[1], set()).add(match[3])
    for action, shas in revisions.items():
        assert len(shas) == 1, f'{action} is pinned at {len(shas)} revisions: {sorted(shas)}'


def test_no_checkout_keeps_the_job_token(tmp):
    del tmp
    checkouts = [(name, step) for name, _, job, _ in _jobs() for step in job.get('steps', [])
                 if step.get('uses', '').startswith('actions/checkout@')]
    assert checkouts
    for name, step in checkouts:
        assert step.get('with', {}).get('persist-credentials') == 'false', name
