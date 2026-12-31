---
name: restore
description: Bring back the version of the live app from before the feature that was just shipped.
argument-hint: "[feature, only when several are open]"
disable-model-invocation: true
allowed-tools: Bash(python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/decide.py" restore *)
---

!`python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/decide.py" restore "$ARGUMENTS"`

The text above is the result, which has already happened. Show it to the user as it is, and stop.
