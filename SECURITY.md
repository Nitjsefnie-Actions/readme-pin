# Security

Report vulnerabilities privately through a
[security advisory on this repository](https://github.com/Nitjsefnie-Actions/readme-pin/security/advisories/new),
not the public issue tracker. Include the action commit SHA, the calling
workflow, the README's pin line and the observed behavior needed to reproduce
the problem. Reproduce only in a repository you control.

In scope are the action and this repository's workflows. The action reads a
README that a pull request controls, and tag names and commit SHAs from GitHub's
API: all of it is untrusted data and must never become shell or Python source.
The highest-value reports show that data being executed, the token leaking, or a
README passing with a pin that is not the commit of one of the two newest
releases.

Executable code comes only from the pinned action's `github.action_path`; the
action never runs code from the checked-out repository. It uses the token only
to read releases and commits, and writes nothing to the repository.

## What happens after you report

A report is acknowledged within three working days and assessed within ten:
whether it reproduces, what it affects and, if it is accepted, roughly when a
fix will land. If the assessment takes longer, or the report is declined, you
are told why. The project has one maintainer, so these times depend on that
person being available.

Disclosure is coordinated with you. A fix is released before any public
description, and the advisory credits you unless you ask otherwise. You are
never asked to hold a report for more than ninety days.
