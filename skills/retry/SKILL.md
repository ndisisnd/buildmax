---
name: retry
description: Give a stopped ticket three new tries with a hint, or have an open finding of the review repaired.
argument-hint: <ticket or finding, such as T1 or REV-2.1> [hint]
disable-model-invocation: true
allowed-tools: Bash(python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/decide.py" retry *)
---

!`python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/decide.py" retry "$ARGUMENTS"`

If the text above says that it can go on, use the `buildmax:build` skill, and add the user's hint to the prompt of that ticket's helper. Otherwise show the text to the user, and stop.
