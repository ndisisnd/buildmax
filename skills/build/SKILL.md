---
name: build
description: Split an approved spec into tickets, the first step of a build. Use it when the user asks to build a feature that has a spec.
argument-hint: "[feature, only when several are open]"
allowed-tools: Bash(python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/build.py" *)
---

!`python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/build.py" check "$ARGUMENTS"`

Unless the text above says "Ready to split", show it to the user as it is, and stop.

Otherwise split that spec into tickets. Read it and the code that it touches. Do not change any file.

- As few tickets as make sense, because each costs a branch, a helper that has to read the project, and a merge. Related work goes into one ticket.
- Each criterion that is not Retired is in exactly one ticket. Minor and Trivial criteria of one requirement share a ticket.
- Tickets are in the order of the work. `after` names the earlier tickets that one needs, or that change a file that it changes too. Tickets without it are built at the same time.
- `rule` is the first of these that fits:
  - `data`: a data migration, or it moves or deletes stored data
  - `api`: it adds or changes an API contract that other code relies on
  - `journey`: it changes code of the core journey, without which the product fails its users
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

Repair what it names. Then show the user the list that it prints, as it is. They approved the spec, so do not ask them to approve the tickets. Then stop: do not start on the tickets.
