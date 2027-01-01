---
name: small
description: Make a small change or fix a bug, from the request to a preview, without a spec. Use it, also when the user does not name it, for every request to fix a bug or to change a text, looks or a setting in a project whose CLAUDE.md mentions buildmax.
argument-hint: <what to change>
---

The user asks for: $ARGUMENTS

That is their approval, so start at once. Ask only when you cannot tell what they want.

Use the skill `buildmax:spec` instead when one of these holds:

- It changes how data is stored, or moves or deletes stored data.
- It adds or changes an API that other code relies on.
- A failure would lose or expose data or money, or block the main use.
- It is a new feature: it takes more than three sentences, or decisions that only the user can make.

Write it down from the request. Do not read the code, because the helper does. Give the change a short name, such as `empty-cart`:

```
python3 -I -S "${CLAUDE_PLUGIN_ROOT}/src/buildmax/small.py" <name> <<'EOF'
change: WHEN the cart is empty THE cart page SHALL show a total of 0.
test: unit
do: Take the last article out of the cart.
see: The total is 0.
EOF
```

- `change`: one sentence with one SHALL, with the exact words on the screen where they matter. Up to three changes, each a block like this, with an empty line between them.
- `test`: `unit` or `integration` for a bug or any other change in behaviour. `none` only for wording, looks and settings. A script looks at the real change.
- `do` and `see`: how the user checks it in the preview.

Do what it prints. Show each progress block as its text says, and add no sentence that says the same. You never edit code or tests yourself, also not by a shell command.
