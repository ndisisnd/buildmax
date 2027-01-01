---
name: retry
description: Give a stopped ticket three new tries with a hint, or have an open finding repaired.
argument-hint: <ticket or finding, such as T1 or REV-2.1> [hint]
disable-model-invocation: true
allowed-tools: Bash(python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/decide.py" retry *)
---

!`python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/decide.py" retry "$ARGUMENTS"`

Do what the line above that starts with `Next:` says, and add the user's hint to the prompt of that ticket's helper. Without such a line, show the text to the user, and stop.
