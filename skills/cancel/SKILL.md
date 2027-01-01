---
name: cancel
description: Cancel one ticket or the whole build of a feature, or with a reason, let something pass that a check stopped.
argument-hint: "[ticket, such as T1] [feature, only when several are open] | <ticket, or finding such as REV-2.1> <reason>"
disable-model-invocation: true
allowed-tools: Bash(python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/decide.py" cancel *)
---

!`python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/decide.py" cancel "$ARGUMENTS"`

The text above is the result, which has already happened. Stop the helpers that still work on what was cancelled. Show the user the text as it is, up to `Next:`. Do what it says from there on. Without `Next:`, stop, and start no timer again.
