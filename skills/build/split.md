Tickets are on. Split what is left to build into tickets. Read the spec and the code that it touches.

- As few tickets as make sense, because each costs a branch, a helper that has to read the project, and a merge. Related work goes into one ticket.
- Each criterion that is left to build is in exactly one ticket. Minor and Trivial criteria of one requirement share a ticket.
- Tickets are in the order of the work. `after` names the earlier tickets that one needs, or that change a file that it changes too. Tickets without it are built at the same time.
- `rule` is the first of these that fits:
  - `data`: a data migration, or it moves or deletes stored data
  - `api`: it adds or changes an API contract that other code relies on
  - `journey`: it changes code behind a journey that a spec in the project calls critical
  - `none`
- `files` stands alone at the end, and names the files behind critical journeys, API contracts and stored data in this project. Leave it out when there are none.
- `why` is one sentence for a product owner that says why the rule fits, or why the ticket is small. The script itself looks at Critical criteria and at the Journey line of the spec.

Record the split:

SCRIPT split FEATURE <<'EOF'
title: Download a month
criteria: CSV-1.1
rule: api
why: The app gets a new address that other programs call.

title: Unusual names
criteria: CSV-1.2, CSV-1.3
after: T1
rule: none
why: It changes the text of one file.

files: src/api/routes.py, src/db/schema.py
EOF

Repair what it names. Then show the user the list that it prints, as it is. They approved the spec, so do not ask them to approve the tickets. Go on at once with `start`.
