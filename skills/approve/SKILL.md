---
name: approve
description: Approve the spec of the open feature, or what changed in it.
argument-hint: "[feature, only when several are open]"
disable-model-invocation: true
allowed-tools: Bash(python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/approve.py" *)
---

!`python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/approve.py" "$ARGUMENTS"`

The text above is the result of the approval, which has already run. Show it to the user as it is.

Only if it says "Approved the spec": commit the spec file by the commit rule of this project. Leave all other files out of the commit, also staged ones. Then stop.
