# Security policy

## Reporting a vulnerability

Please don't open a public issue for a security problem. Report it privately through
[GitHub's private vulnerability reporting](https://github.com/ndisisnd/buildmax/security/advisories/new).
It goes straight to the maintainer and stays closed until there is a fix.

Include what you can: what the issue is, how to reproduce it, and what an attacker
could do with it. A rough report is more useful than no report.

You will be credited in the advisory unless you would rather not be.

## Supported versions

Fixes land on `main`. There are no maintained release branches, so use the latest version.

## Scope

buildmax runs on your computer, inside Claude Code. It runs hooks and Python scripts, runs your
project's commands, installs tools, commits code, and can open pull requests and put your app
online through tools you are logged in to. A flaw could therefore affect your files, your
accounts or your live app.

## Disclosure

Report privately, and please hold off on publishing until a fix is out.
