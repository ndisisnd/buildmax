"""The text that a helper gets when it starts: its ticket, the rules and the steps."""

from buildmax import build, outline, scans, spec
from buildmax.state import StateError

RULES = """Rules
- Write the least code that meets the criteria. First look for something in the project to reuse.
- Build nothing that no criterion names: no spare options, no layer with one user, no handling of cases that cannot happen.
- Prefer what the language and the installed packages offer. A new package needs this line in the commit message: `Package <name>: <why nothing else does it>`.
- Remove code that your change leaves unused. This deletes whole files, with one path on each line:
   {command} remove {where} <<'EOF'
<path>
EOF
- Do not commit in another way, and leave CHANGELOG.md and the spec alone.
- When it cannot be done, or the spec is wrong or misses something that you need, do not try further. Say why, and end:
   {command} stuck {where} <<'EOF'
<why>
EOF"""
REPAIR = """These were found in the finished feature. Change only what these findings name, and give a test of the reviewer a place and a name that fit the project. Remove code that is not needed together with its tests."""
REPORTED = """The user found this at the preview, where the tests had passed. So first write a test that fails for it, with the ID of its criterion in the name, and run it with `test`. Only looks and wording go without."""
RED = "{command} red {where}"
TESTS = (
    (
        "Write a test for each of these criteria, at its test level: {tested}. Start its name with the "
        'ID, such as "CSV-1.1 gives every payment" or test_csv_1_1_gives_every_payment. Test each '
        "behaviour once, through what users or other code see."
    ),
    f"Run this. It checks that the tests fail before the code exists:\n   {RED}",
)
LEAVE_TESTS = (
    "Read the tests, which another helper wrote: {tests}. Change one only where it is wrong for its "
    "criterion, or breaks a commit check. Then `finish` stops, and the test helper decides about it."
)
JUDGE_TESTS = (
    (
        "You decide about the tests, and write no other code. The code helper changed them as shown "
        "below. Keep a change that repairs a mistake or satisfies a commit check, while the test still "
        "proves its criterion. Undo one after which the test proves less."
    ),
    f"Record the tests, and tell the user in one sentence why you kept a change:\n   {RED} <<'EOF'\n<why>\nEOF",
    (
        "Finish the ticket. When this names a problem, stop, and report it:\n"
        "   {command} finish {where}\n\n{changed}"
    ),
)
MORE_TESTS = (
    "This ticket turned out to be large, and its code is written. Read its tests: {tests}. Add a "
    "test only for what can break there and none of them shows, with the ID of its criterion in the "
    "name. Add none that proves the same again, and write no other code."
)
CODE = (
    "Write the code.",
    "Run the related tests as often as you like:\n   {command} test {where}",
    """Run this until it says "Finished". It repairs the format, then tests, checks, commits and merges. The ticket stops after three failed tries, so repair all that it names first:
   {command} finish {where} <<'EOF'
<emoji> <type>(<area>): <what it does, such as: add a download button>

<One or two plain sentences: what a person can now do, and why.>

Technical:
- <path> — <change, with a line for each file that you changed>{spec}
EOF
   Types: ✨ feat, 🐛 fix, 💄 style, ♻️ refactor, 🔧 chore. The first line has at most 72 characters. Add no attribution.""",
)


def brief(work, paths=()):
    """Return all that a helper needs to know. `paths` are files to start from."""
    found = spec.check(work.common_dir, work.feature)
    if set(found.waiting) & set(work.criteria):
        raise StateError(
            "The spec of this ticket changed. Ask the user to approve it first, in their own "
            "words or with /buildmax:approve. A helper cannot ask: stop and report this."
        )
    names = f" {' '.join(work.criteria)}" if work.whole else ""
    words = {
        "command": build.HELPER,
        "where": f"{work.id} {work.feature}{names}",
        "tested": ", ".join(work.unproven() or build.unproven({}, work.criteria)),
        "spec": ""
        if work.small
        else f"\n\nSpec: {', '.join(work.criteria)} ({spec.SPECS}/{work.feature}.md)",
        "tests": ", ".join(work.ticket.get("tests", {})),
        "changed": "\n".join(map(work.change_of, work.changed_tests())),
    }
    if not work.large:
        untested = work.unproven() and not work.passes("tests that fail first")
        steps = (*(TESTS if untested else ()), *CODE)
    elif work.turn == "judge":
        steps = (MORE_TESTS, *JUDGE_TESTS[1:]) if work.ticket.get("late") else JUDGE_TESTS
    elif not work.turn:
        steps = (*TESTS, "Stop, and report. Another helper writes the code.")
    else:
        steps = (*((LEAVE_TESTS,) if words["tests"] else ()), *CODE)
    names = work.git("ls-files", "--deduplicate", "--", *scans.EDITED).splitlines()
    shown = ", ".join(names) if len(names) <= 300 else "too many to list"
    tops = [lines[0][len("worktree ") :] for lines in spec.worktrees(work.common_dir).values()]
    start = outline.start_here(work.folder, paths, tops)
    return "\n".join(
        [
            f"Ticket {work.id}: {work.ticket['title']}. {work.ticket['reason']}",
            f"Work only in {work.folder}, and give your tools full paths. Its files: {shown}",
            *((f"The rest of the spec, only if you need it: {found.path}",) if found.path else ()),
            *(("", start) if start else ()),
            "",
            "Criteria (ID | severity | text | test level)",
            *(f"- {name} | {text}" for name, text in work.criteria.items()),
            *((REPAIR,) if work.findings else ()),
            *((REPORTED,) if any(name.startswith("TRY") for name in work.findings) else ()),
            *(
                f"\nThe reviewer's test for {name}, which fails now:\n{finding['test']}"
                for name, finding in work.findings.items()
                if finding.get("test")
            ),
            "",
            RULES.format(**words),
            "",
            "Steps",
            *(f"{number}. {step.format(**words)}" for number, step in enumerate(steps, 1)),
        ]
    )
