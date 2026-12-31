# readme-pin

Fail when a README's install pin of its own action is neither of the two newest releases.

Dependabot moves the `uses:` pins in workflows and never in markdown, so the
install line a README shows, `uses: <owner>/<name>@<sha> # <tag>`, goes stale
unnoticed. This action reads that line and compares it with the repository's
published releases instead of leaving the check to a reviewer's memory.

It is for a repository that publishes an action, tags its versions as GitHub
releases, and shows exactly one `uses:` line of that action in its `README.md`,
pinned at a full commit SHA with the release's tag as the comment. A README that
shows `@v1`, or more than one example of its action, cannot pass.

## Usage

Add one workflow, `.github/workflows/readme-pin.yml`, with one job named
`readme-pin`, to the repository whose README carries the pin. It runs on the
runner's `python3` (standard library only) and the runner's `gh`:

```yaml
name: readme-pin

on:
  push:
    branches: [main, master]
  pull_request:
  workflow_dispatch:

permissions:
  contents: read

concurrency:
  group: readme-pin-${{ github.event_name == 'push' && github.sha || github.ref }}
  cancel-in-progress: true

jobs:
  readme-pin:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: Nitjsefnie-Actions/readme-pin@8471671d8ff00e65da6715c28de1dfa5b5b53ed3 # v1.0.4
        with:
          action: <owner>/<name>
```

Replace `<owner>` and `<name>` with the owner and name of the repository that
publishes your action, as its README's `uses:` line spells them. A default
branch named neither `main` nor `master` is added to the `branches:` list. The
readme-pin line names a release of this action; this repository runs the action
on its own README, so its CI fails once that line falls behind the two newest
releases.

The workflow has no path filter: a required check whose workflow did not run is
never reported and blocks the pull request.

Add the `readme-pin` job as a required context in the repository's ruleset: a
new job blocks a merge only once the ruleset names it.

| Input | Default | Effect |
|---|---|---|
| `action` | `${{ github.repository }}` | The `owner/name` whose pin the README carries. Set it explicitly, so a fork or a renamed repository still matches its README. An empty value fails the step. |
| `github-token` | `${{ github.token }}` | The token that reads the repository's releases and commits. |

## What it checks

- `README.md` in the job's workspace (`$GITHUB_WORKSPACE`), read as UTF-8, holds
  exactly one pin line: a line that, stripped of surrounding whitespace,
  contains `uses: <action>@`. Zero or several fail the step before any commit
  is looked up.
- The pinned SHA is the text after that line's first `@` up to the next space.
  The comment is everything after that space, stripped.
- The candidates are the two newest published releases of the repository the
  workflow runs in (`GITHUB_REPOSITORY`), not of `action`, in the order the API
  lists them. One page of ten releases is read; drafts and prereleases are
  dropped, so one never counts as newest, and a third release is never a
  candidate. No candidate fails the step.
- Each candidate's tag is resolved to its commit SHA, once per tag in a run.
  The pin passes only when its SHA is a candidate's: a release tags the main
  branch's tip after the commit carrying the README merged, so the README can
  name the newest release only from a later commit, and the previous release is
  still current.
- The comment must read `# <tag>` for the release the SHA belongs to, exactly:
  another tag, a bare `#` and trailing text such as `# v1.2.3 (latest)` fail.
- A pass prints `README.md pins <tag>` and exits 0. Every failure prints its
  message on stderr and exits 1, including a `gh api` call that exits nonzero
  (`cannot read <endpoint>: <gh's stderr>`) or runs past its 20-second limit.
  A call gh reports as HTTP 5xx or 429, one whose connection fails before or
  during the answer (a DNS failure, a reset, an unexpected EOF), or one past
  that limit, is made up to three times, 5 and then 10 seconds apart, and a
  failure after a retry ends its message with `(<n> attempts)`. Any other
  status and a missing `gh` fail at once. Each attempt that is retried prints
  `attempt <n> of 3 to read <endpoint> failed (<cause>); retrying in <s> s` on
  stderr, the cause being `HTTP <status>`, gh's line naming the connection
  fault, or `timed out after 20 s`.
- A run makes at most three calls (the releases, then two tags), so their worst
  case, pauses included, is about 225 seconds: a job with `timeout-minutes: 5`
  ends with the action's verdict whenever its set-up and checkout take under
  about 75 seconds.

## Development and community

See [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md).
Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

## License

Licensed under [MITNC-1.1](LICENSE) (MIT + No Capture). It gives the MIT permissions to everyone except the AI labs its section 2 excludes, and is source-available, not OSI open source. Versions published under MIT stay under [MIT](LICENSES/MIT.txt).
