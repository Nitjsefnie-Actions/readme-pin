#!/usr/bin/env python3
"""Fail when README.md's install pin of an action is more than one release behind."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path


def parse(text, action):
    pin = f'uses: {action}@'
    lines = [line.strip() for line in text.splitlines() if pin in line]
    if len(lines) != 1:
        return None, f'expected exactly one "{pin}" line in README.md, found {len(lines)}'
    sha, _, rest = lines[0].partition('@')[2].partition(' ')
    return (sha, rest.strip()), None


def verdict(text, action, releases, resolve):
    pinned, problem = parse(text, action)
    if pinned is None:
        return False, problem
    sha, comment = pinned
    if not releases:
        return False, 'no published release to compare the README pin with'
    # releases are tags, newest first
    accepted = next((tag for tag in releases if sha == resolve(tag)), None)
    if accepted is None:
        newest = releases[0]
        return False, (f'README.md pins {sha}, '
                       f'but the newest release is {newest} ({resolve(newest)})')
    if comment != f'# {accepted}':
        return False, f'README.md pins {accepted} but its comment reads {comment!r}'
    return True, f'README.md pins {accepted}'


TIMEOUT = 20  # seconds per attempt: 3 calls * (3 * 20 + 15) = 225 s a run
RETRY_DELAYS = (5, 10)  # seconds before attempts 2 and 3
# gh prints `HTTP <status>`, bare or after a message, and an answer that never came or was cut off
# as the connection's own error, without the `gh: ` it puts before an answer's message.
TRANSIENT = re.compile(
    r'HTTP (5\d\d|429)|'
    r'^(Get "http|error connecting to \S|read tcp |unexpected EOF|stream error: ).*', re.M)


def _gh(endpoint):
    for attempt, delay in enumerate((*RETRY_DELAYS, None), start=1):
        try:
            done = subprocess.run(['gh', 'api', endpoint], capture_output=True, text=True,
                                  timeout=TIMEOUT)
        except subprocess.TimeoutExpired as error:
            problem, cause = str(error), f'timed out after {error.timeout} s'
        except OSError as error:
            problem, cause = str(error), None
        else:
            if done.returncode == 0:
                return json.loads(done.stdout)
            problem = done.stderr.strip()
            fault = TRANSIENT.search(problem)
            cause = fault.group(0) if fault else None
        if delay is None or cause is None:
            tried = f' ({attempt} attempts)' if attempt > 1 else ''
            raise SystemExit(f'cannot read {endpoint}: {problem}{tried}')
        print(f'attempt {attempt} of {len(RETRY_DELAYS) + 1} to read {endpoint} failed ({cause}); '
              f'retrying in {delay} s', file=sys.stderr)
        time.sleep(delay)
    raise AssertionError('unreachable: the last attempt has no delay')


def _typed(value, kind):
    if not isinstance(value, kind):
        raise TypeError(f'expected {kind.__name__}, got {type(value).__name__}')
    return value


def _read(endpoint, pick):
    try:
        return pick(_gh(endpoint))
    except (ValueError, KeyError, TypeError) as error:
        raise SystemExit(f'cannot read {endpoint}: unexpected output: {error!r}') from error


def main():
    action = os.environ.get('README_PIN_ACTION', '')
    if not action:
        print('the action input is empty', file=sys.stderr)
        return 1
    repository = os.environ.get('GITHUB_REPOSITORY', '')
    if not repository:
        print('GITHUB_REPOSITORY is unset', file=sys.stderr)
        return 1
    # A release tags main's tip after the commit carrying the README merged, so
    # the README cannot name the newest release yet: it or the one before is current.
    releases = _read(f'repos/{repository}/releases?per_page=10', lambda listed: [
        _typed(release['tag_name'], str) for release in _typed(listed, list)
        if not _typed(release['draft'], bool)
        and not _typed(release['prerelease'], bool)][:2])
    shas = {}

    def resolve(tag):
        if tag not in shas:
            shas[tag] = _read(f'repos/{repository}/commits/{tag}',
                              lambda commit: _typed(commit['sha'], str))
        return shas[tag]

    readme = Path(os.environ.get('GITHUB_WORKSPACE', '.')) / 'README.md'
    try:
        text = readme.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as error:
        print(f'cannot read README.md: {error}', file=sys.stderr)
        return 1
    ok, message = verdict(text, action, releases, resolve)
    print(message, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
