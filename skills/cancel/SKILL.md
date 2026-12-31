---
name: cancel
description: Cancel one ticket or the whole build of a feature, or accept an open finding of the review.
argument-hint: "[ticket, such as T1] [feature, only when several are open] | <finding, such as REV-2.1> <reason>"
disable-model-invocation: true
allowed-tools: Bash(python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/decide.py" cancel *)
---

!`python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/decide.py" cancel "$ARGUMENTS"`

The text above is the result, which has already happened. Stop the helpers that still work on what was cancelled. Then show the text to the user as it is. After one ticket or finding, go on with the `buildmax:build` skill. After the whole build, stop.
