---
name: setup
description: Set up buildmax and the kermit commit style in this repo.
disable-model-invocation: true
allowed-tools: Bash(python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/setup_repo.py")
---

!`python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/setup_repo.py"`

The text above is the whole result of the setup, which has already run. Show it to the user as it is. Do not run any command and do not edit any file.

Only if it says that the command was moved to the background: the setup is still installing. Tell the user so, wait until it finishes, then read its output file and show that.
