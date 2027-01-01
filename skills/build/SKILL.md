---
name: build
description: Build a feature from its approved spec until it is live, or go on with a build. Use it when the user asks to build a feature that has a spec, to see its preview, or says that something is wrong in the preview.
argument-hint: "[feature, only when several are open] [with tickets | no tickets]"
allowed-tools: Bash(python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/build.py" *)
---

!`python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/build.py" check "$ARGUMENTS"`

Do what the text above says comes next. When it names nothing to do, show it to the user as it is, and stop.

Agents write, run and review all code and tests. You never do, also not by a shell command. Only the user turns tickets on or off, by saying so.

- Start all the agents that it names in one message, with the Agent tool and the prompt as it is printed. Only a helper's prompt gets something added: the paths of files that you already know, as the text says.
- Each time an agent reports, run this alone, without `cd`, with the name of the spec's feature, with `run_in_background` and without a timeout. It can take many minutes, so end your turn. When you are told that it ended, read its output file with Read, and do what it says. Leave an agent that still works alone. Every other command of this script runs in the background too.

```
python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/build.py" start <feature>
```

- When a helper found something wrong or missing in the spec, ask the user, with the answer that you recommend. Never decide it yourself. They answer by typing `/buildmax:spec <their answer>`, because only that lets you change the spec.
- When a ticket stopped, or a finding waits for a decision, tell the user the cause in plain English and the choices that the script names. Go on with the other work.

- When the user says in the chat that something is wrong in the preview, record their own words, with the IDs of the criteria that it is about. This is never a way to accept: that is only for the user, with `/buildmax:accept`.

```
python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/build.py" wrong <feature> <<'EOF'
<what is wrong> (<IDs>)
EOF
```

The script and its timer print progress blocks. Show each one as its text says, and add no sentence that says the same. The review and the preview follow by themselves, so do not ask for them.

The user cannot see the text at the top. When it holds a progress block, do first what it says. Then, when the agents are started, and not before, end your turn with that block as your whole message, exactly as it is, in a code block.
