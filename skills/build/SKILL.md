---
name: build
description: Build a feature from its approved spec, or go on with a build. Use it when the user asks to build a feature that has a spec.
argument-hint: "[feature, only when several are open] [no tickets]"
allowed-tools: Bash(python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/build.py" *)
---

!`python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/build.py" check "$ARGUMENTS"`

- "Ready to split": do step 1, then step 2.
- "The tickets of": go to step 2.
- Anything else: show it to the user as it is, and stop.

Helpers write and run all code and tests. You never do, also not by a shell command. Only the user turns tickets off, by saying so.

## 1. Split

Split what is left to build into tickets. Read the spec and the code that it touches.

- As few tickets as make sense, because each costs a branch, a helper that has to read the project, and a merge. Related work goes into one ticket.
- Each criterion that is left to build is in exactly one ticket. Minor and Trivial criteria of one requirement share a ticket.
- Tickets are in the order of the work. `after` names the earlier tickets that one needs, or that change a file that it changes too. Tickets without it are built at the same time.
- `rule` is the first of these that fits:
  - `data`: a data migration, or it moves or deletes stored data
  - `api`: it adds or changes an API contract that other code relies on
  - `journey`: it changes code behind a journey that a spec in the project calls critical
  - `none`
- `why` is one sentence for a product owner that says why the rule fits, or why the ticket is small. The script itself looks at Critical criteria and at the Journey line of the spec.

Record the split, with the name of the spec's feature:

```
python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/build.py" split <feature> <<'EOF'
title: Download a month
criteria: CSV-1.1
rule: api
why: The app gets a new address that other programs call.

title: Unusual names
criteria: CSV-1.2, CSV-1.3
after: T1
rule: none
why: It changes the text of one file.
EOF
```

Repair what it names. Then show the user the list that it prints, as it is. They approved the spec, so do not ask them to approve the tickets. Go on at once.

## 2. Build

Run this alone, without `cd`. It starts what can start, and says for each ticket what comes next:

```
python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/build.py" start <feature>
```

- Start all the helpers that it names in one message, with the Agent tool, the agent `buildmax:helper`, and the prompt as it is printed.
- Each time a helper reports, run the command again, and start the new helpers that it names. Leave a helper that still works alone.
- When a helper found something wrong or missing in the spec, ask the user. Never decide it yourself. `/buildmax:spec` changes the spec.
- When a ticket stopped, tell the user the cause in plain English and the choices that the script names. Go on with the other tickets.

Between steps, tell the user in one short sentence what happens. When nothing is left to start or to wait for, say what was built, by criterion and in plain English, what is not, and which tests changed and why. Then stop.
