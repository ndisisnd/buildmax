---
name: cancel
description: Cancel one ticket or the whole build of a feature.
argument-hint: "[ticket, such as T1] [feature, only when several are open]"
disable-model-invocation: true
allowed-tools: Bash(python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/decide.py" cancel *)
---

!`python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/decide.py" cancel "$ARGUMENTS"`

The text above is the result, which has already happened. Stop the helpers that still work on what was cancelled. Then show the text to the user as it is. After one cancelled ticket, go on with the others.
