"""What a helper runs while it builds a ticket:

    helper.py brief | code | test | red | finish TICKET FEATURE [CRITERION ...]

`red` checks that the new tests fail before the code exists. `finish` reads a commit message from
stdin, checks and commits the work, and merges it into the feature branch.

A large ticket has a helper for the tests and one for the code, who begins with `code` instead of
`brief`. From then on a change to those tests stops the merge, until a helper that the main thread
starts has judged it (see `_dispute`).
"""

import difflib
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import build, checks, log, run_tests, scans, spec, state
from buildmax.state import StateError, change

TRIES = 3
TEST_FILE = re.compile(
    r"(^|/)(tests?|__tests__|e2e)/|[._-](test|spec)s?\.|(^|/)(test_[^/]*|conftest\.py)$|Tests?\.\w+$"
)
# Certain mistakes in a test file. A name that is not there yet is no mistake: the code adds it.
MISTAKE = re.compile(
    r"Transform failed|Parse failure|IndentationError|TabError"
    r"|SyntaxError(?!: The requested module)"
)
# A package in pyproject.toml, where it is in quotes, or in requirements.txt.
REQUIREMENT = re.compile(
    r"""(?:["']|^)([A-Za-z0-9][\w.-]*)(?:\[[^\]]*\])?\s*(?:[<>~=!]=|[<>@]|$)""", re.MULTILINE
)

CONTENT = re.compile(r"\.(Passed|\(no files to check\)Skipped)$")

RULES = """Rules
- Write the least code that meets the criteria. First look for something in the project to reuse.
- Build nothing that no criterion names: no spare options, no layer with one user, no handling of cases that cannot happen.
- Prefer what the language and the installed packages offer. A new package needs this line in the commit message: `Package <name>: <why nothing else does it>`.
- Remove code that your change leaves unused.
- Do not commit in another way, and leave CHANGELOG.md and the spec alone.
- When the spec is wrong or misses something that you need, stop, and report what."""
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
- <path> — <change, with a line for each file that you changed>

Spec: {ids} ({spec})
EOF
   Types: ✨ feat, 🐛 fix, 💄 style, ♻️ refactor, 🔧 chore. The first line has at most 72 characters. Add no attribution.""",
)


class FailedTryError(StateError):
    """The work was judged and is not good enough yet, which counts as a try."""


class Work:
    """The part of a ticket that one helper does, in the folder where it happens."""

    def __init__(self, common_dir, feature, ticket_id, names=()):
        self.common_dir, self.feature, self.id = common_dir, feature, ticket_id
        current = state.load(common_dir)[feature]
        self.ticket = current["tickets"].get(ticket_id)
        if not self.ticket or self.ticket["status"] != "building" or self.ticket.get("stopped"):
            why = (self.ticket or {}).get("stopped") or "It is finished, cancelled or not started."
            raise StateError(
                f"Nobody works on ticket {ticket_id} now. Stop, and report this. {why}"
            )
        unknown = set(names) - set(self.ticket["criteria"])
        if unknown:
            raise StateError(f"Not in ticket {ticket_id}: {', '.join(sorted(unknown))}.")
        left = build.to_build(current)
        self.criteria = {
            name: left[name] for name in names or self.ticket["criteria"] if name in left
        }
        found = current.get("review", {}).get("findings", {})
        self.findings = {name: found[name] for name in self.criteria if name in found}
        self.whole = self.ticket["branch"] == feature
        self.large = self.ticket["size"] == "large"
        self.folder = build.ticket_folder(common_dir, self.ticket["branch"])
        self.since = self.git("merge-base", "HEAD", f"refs/heads/{feature}").strip()

    @property
    def turn(self):
        return self.ticket.get("turn")

    def git(self, *args, ok=(0,), **more):
        result = subprocess.run(
            ["git", "-c", "core.quotepath=off", *args],
            cwd=self.folder,
            check=False,
            capture_output=True,
            text=True,
            **more,
        )
        if result.returncode not in ok:
            raise StateError(f"Git could not do this. {result.stderr.strip()}")
        return result.stdout

    def save(self, **values):
        with change(self.common_dir, self.feature) as current:
            current["tickets"][self.id].update(values)
        self.ticket.update(values)

    def unproven(self):
        """Return the criteria with a test level, of which no test was seen failing."""
        return build.unproven(self.ticket, self.criteria)

    def read(self, file):
        return read(self.folder, file)

    def changed_files(self):
        return sorted(run_tests.changed_files(self.folder, self.since))

    def hashes(self, files):
        """Return git's hash of each file that is there. Git keeps the text under that hash."""
        there = [file for file in files if os.path.isfile(os.path.join(self.folder, file))]
        found = self.git("hash-object", "-w", "--", *there).split() if there else []
        return dict(zip(there, found))

    def changed_tests(self):
        """Return the test files that are not as they were when they failed."""
        tests = self.ticket.get("tests", {})
        now = self.hashes(tests)
        return [file for file, found in tests.items() if now.get(file) != found]

    def note_change(self, files, why):
        """Keep for the user's summary which tests changed after they failed."""
        self.save(changes=[*self.ticket.get("changes", []), f"{', '.join(files)}. {why}"])

    def change_of(self, file):
        """Return what changed in a test since it failed."""
        before = self.git("cat-file", "blob", self.ticket["tests"][file]).splitlines()
        now = self.read(file).splitlines()
        return "\n".join(difflib.unified_diff(before, now, f"{file} before", file, lineterm=""))


def read(folder, file):
    """Return the text of a file, empty when it is not there."""
    try:
        with open(os.path.join(folder, file), encoding="utf-8", errors="replace") as opened:
            return opened.read()
    except FileNotFoundError:
        return ""


def brief(work):
    """Return all that a helper needs to know."""
    found = spec.check(work.common_dir, work.feature)
    if set(found.waiting) & set(work.criteria):
        raise StateError("The spec of this ticket changed. The user types /buildmax:approve first.")
    names = f" {' '.join(work.criteria)}" if work.whole else ""
    words = {
        "command": build.HELPER,
        "where": f"{work.id} {work.feature}{names}",
        "ids": ", ".join(work.criteria),
        "tested": ", ".join(work.unproven() or build.unproven({}, work.criteria)),
        "spec": os.path.join(spec.SPECS, f"{work.feature}.md"),
        "tests": ", ".join(work.ticket.get("tests", {})),
        "changed": "\n".join(map(work.change_of, work.changed_tests())),
    }
    if not work.large:
        steps = (*(TESTS if work.unproven() else ()), *CODE)
    elif work.turn == "judge":
        steps = (MORE_TESTS, *JUDGE_TESTS[1:]) if work.ticket.get("late") else JUDGE_TESTS
    elif not work.turn:
        steps = (*TESTS, "Stop, and report. Another helper writes the code.")
    else:
        steps = (*((LEAVE_TESTS,) if words["tests"] else ()), *CODE)
    names = work.git("ls-files", "--", *scans.EDITED).splitlines()
    shown = ", ".join(names) if len(names) <= 300 else "too many to list"
    return "\n".join(
        [
            f"Ticket {work.id}: {work.ticket['title']}. {work.ticket['reason']}",
            f"Work only in {work.folder}, and give your tools full paths. Its files: {shown}",
            f"The rest of the spec, only if you need it: {found.path}",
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
            RULES,
            "",
            "Steps",
            *(f"{number}. {step.format(**words)}" for number, step in enumerate(steps, 1)),
        ]
    )


def take_over(work):
    """Begin the turn of the code helper of a large ticket, and return its brief."""
    if work.unproven():
        raise StateError(f"No failing test was seen yet for {', '.join(work.unproven())}.")
    if work.changed_tests():
        _dispute(work)
    work.save(turn="code")
    return brief(work)


def _dispute(work):
    """Stop because the tests of a large ticket changed. Only build.py start ends this.

    This does not hold a helper that means to cheat: it can make the tests weaker through a file
    that is not a test, such as a setting of the test runner, or write into the saved state. But
    both go beyond its brief, and the second one asks the user.
    """
    work.save(turn="disputed")
    raise StateError(
        f"These tests changed after the test helper finished them: {', '.join(work.changed_tests())}"
        ". Stop, and report this. Another test helper now decides if the test was wrong."
    )


def red(work, why=""):
    """Record that the tests of the criteria fail before the code exists. Return what to show.

    The helper that judges changed tests says why they changed.
    """
    changed = work.changed_tests()
    judges = work.turn == "judge"
    if changed and work.turn and not judges:
        _dispute(work)
    if (changed or work.ticket.get("late")) and judges and not why.strip():
        raise StateError("Say on stdin what changed in the tests and why, as in your ticket.")
    files = [file for file in work.changed_files() if TEST_FILE.search(file)]
    checks.tidy(work.folder, files)
    found = run_tests.run_files(work.folder, files)
    names = {test: " > ".join(dict.fromkeys(test)) for test in found}
    broken = [names[test] for test, reason in found.items() if reason and MISTAKE.search(reason)]
    if broken:
        shown = "\n".join(run_tests.short(found[test]) for test in found if names[test] in broken)
        raise StateError(f"This is a mistake in the test, not a missing behaviour:\n{shown}")

    unproven = work.unproven()
    new = set(files) - set(work.git("ls-tree", "-r", "--name-only", work.since).splitlines())
    new -= set(work.ticket.get("tests", {}))
    passed = [
        names[test]
        for test, reason in found.items()
        if not reason
        and (
            any(carries(names[test], name) for name in unproven)
            or (not _has_id(names[test]) and any(run_tests.is_in(test, file) for file in new))
        )
    ]
    if passed:
        raise StateError(
            "\n- ".join(["These pass before the code exists, so they prove nothing:", *passed])
            + "\nMake each one check what is not there yet, or take it out. Then run this again."
        )
    failed = {test: reason for test, reason in found.items() if reason}
    text = "\n".join(names[test] for test in failed)
    if any(test[1] in ("loading", test[0]) for test in failed):  # Its tests have no names yet.
        text += "".join(map(work.read, files))
    proven = {name: work.criteria[name] for name in unproven if carries(text, name)}
    work.save(red={**work.ticket.get("red", {}), **proven}, tests=work.hashes(files))
    if judges:
        if changed or work.ticket.get("late"):
            work.note_change(changed or files, why.strip())
        work.save(turn="code", late=False)
    lines = [f"- {names[test]}: {_reason(reason)}" for test, reason in failed.items()]
    if lines:
        lines.insert(
            0, "These fail now. Check that it is for the missing behaviour, not a mistake:"
        )
    problems = checks.judge(work.folder, files)
    if problems:
        lines.append(
            "These would stop the commit. Repair each one that the missing code does not explain:\n"
            + problems
        )
    missing = work.unproven()
    if missing:
        lines.append(f"No failing test yet, with the ID in its name: {', '.join(missing)}")
    return "\n".join(lines or ["Every criterion has its test. Go on."])


def carries(text, criterion):
    """Return whether a test's name holds the ID, also as test_csv_1_1_name."""
    return re.search(re.sub(r"\W", r"[\\W_]", criterion) + r"(?!\d)", text, re.IGNORECASE)


def _has_id(name):
    return re.search(r"[A-Z][A-Z0-9]*[\W_]\d+[\W_]\d+", name, re.IGNORECASE)


def _reason(text):
    lines = [line.strip() for line in text.strip().splitlines()]
    return next((line for line in lines if line.startswith("E ")), lines[0])[:200]


def finish(work, message):
    """Check, commit and merge the work. Return what to show."""
    message = message.strip() or work.ticket.get("message", "")
    work.save(message=message)
    if work.unproven():
        raise StateError(
            f"No failing test was seen yet for {', '.join(work.unproven())}. Write it, and run `red`."
        )
    changed = work.changed_tests()
    if work.large and changed:
        _dispute(work)
    if work.large and (not work.turn or work.ticket.get("late")):
        raise StateError("Stop, and report. Another helper goes on with this ticket.")
    if not work.whole:
        _undo_own_commits(work)
    message, files, own = _own_files(work, message)
    if not message and work.git("status", "--porcelain"):
        raise StateError("Give the commit message on stdin, as in your ticket.")
    reasons = message + work.git("log", "--format=%B", f"{work.since}..HEAD")
    bare = [
        name
        for name in new_packages(work, files)
        if not re.search(rf"^Package {re.escape(name)}: *\S", reasons, re.MULTILINE)
    ]
    if bare:
        raise StateError(
            f"This adds a package without a reason: {', '.join(bare)}. Do without it, or add a line "
            f"to the commit message: `Package {bare[0]}: <why nothing else does it>`."
        )
    checks.tidy(work.folder, set(files) & set(own) if work.whole else files)
    _test(work)
    _commit(work, message, own)
    if not work.whole and not work.large:
        _check_size(work)
    while not work.whole and not _merge(work):
        _take_in_others(work)
        _test(work)
    seconds = round(time.time() - work.ticket.get("started", time.time()))
    lines = count_lines(work)
    with change(work.common_dir, work.feature) as current:
        build.finish_ticket(current, work.id, work.criteria)
        commits = (work.since, work.ticket["commit"])
        build.note_affected(work.common_dir, current, commits, work.criteria)
    if changed:
        work.note_change(changed, "The helper of this small ticket changed it with the code.")
    done = ", ".join(work.criteria)
    log.add(
        *(work.common_dir, work.feature, "merge ticket", "passed", done, work.id, seconds), **lines
    )
    return (
        f"Finished: {done} are on the branch {work.feature}. Code +{lines['added']} "
        f"-{lines['removed']}, tests +{lines['tests_added']} -{lines['tests_removed']}."
    )


def _check_size(work):
    """Stop the merge when a small ticket changed what makes one large. Its tests get another look."""
    risky = state.load(work.common_dir)[work.feature].get("risky", [])
    hit = [file for file in work.changed_files() if file in risky]
    if hit:
        reason = f"It changed {', '.join(hit)}, which much depends on."
        work.save(size="large", reason=reason, turn="judge", late=True)
        raise StateError(
            f"{reason} So this ticket is large now. Your work is committed. Stop, and report this. "
            "Another helper strengthens the tests before the merge."
        )


def _own_files(work, message):
    """Return the message, all changed files, and those to commit.

    Without tickets, the user can edit files in the same folder. So there the message names what the
    helper changed, and names apart what it did not.
    """
    if not work.whole:
        return message, work.changed_files(), ["."]
    status = work.git("status", "--porcelain", "-z", "--no-renames", "-uall").split("\0")[:-1]
    others = " ".join(re.findall(r"^Not mine:(.*)", message, re.MULTILINE))
    message = re.sub(r"^Not mine:.*\n?", "", message, flags=re.MULTILINE).strip()

    def named(file, text):
        return re.search(rf"(?<![\w./-]){re.escape(file)}(?![\w/-]|\.\w)", text)

    own = [line[3:] for line in status if not named(line[3:], others)]
    unnamed = [file for file in own if not named(file, message)]
    if message and unnamed:
        raise StateError(
            f"The commit message does not name these changed files: {', '.join(unnamed)}. Add a line "
            "for each one that you changed. Leave the user's own files out of the commit with a line "
            "`Not mine: <path>, <path>`."
        )
    return message, work.changed_files(), own


def _undo_own_commits(work):
    """Make the helper's own commits one again, because they may have skipped the checks."""
    last = work.ticket.get("commit", work.since)
    head = work.git("rev-parse", "HEAD").strip()
    if head != last and not work.git("rev-list", "--merges", f"{last}..HEAD"):
        work.git("reset", "-q", "--soft", last)


def _test(work):
    before = len(log.rows(work.common_dir, work.feature))
    passed, shown = run_tests.run_tests(work.folder, work.since)
    # An unreliable test does not stop a ticket, unless its repair is what the ticket is for.
    again = any(
        name in finding["text"]
        for row in log.rows(work.common_dir, work.feature)[before:]
        for _, name, *_ in row.get("unstable", ())
        for finding in work.findings.values()
    )
    if not passed or again:
        raise FailedTryError(shown)


def _commit(work, message, own=(".",)):
    since = work.ticket.get("commit", work.ticket["base"])
    skipped = work.whole and work.git("rev-parse", "HEAD").strip() != since
    if work.whole:
        work.git("reset", "-q")  # The user can have staged files of their own.
    if own:
        work.git("add", "-A", "--", *own)
    merging = os.path.exists(work.git("rev-parse", "--git-path", "MERGE_HEAD").strip())
    if merging or work.git("diff", "--cached", "--name-only"):
        # A merge has its own message already.
        source = ("--no-edit", "--cleanup=strip") if merging else ("-F", "-")
        made = subprocess.run(
            ["git", "commit", "-q", *source],
            cwd=work.folder,
            input=message,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        if made.returncode:
            lines = [line for line in made.stdout.splitlines() if not CONTENT.search(line)]
            shown = "\n".join(lines)[-4000:].strip()
            raise FailedTryError(f"The commit checks stopped this:\n{shown}")
    if skipped and os.path.exists(os.path.join(work.folder, "prek.toml")):
        # Not undone as above, because without tickets a commit can also be the user's.
        command = ["prek", "run", "--from-ref", since, "--to-ref", "HEAD"]
        checked = subprocess.run(
            command, cwd=work.folder, check=False, capture_output=True, text=True
        )
        if checked.returncode:
            shown = checked.stdout[-4000:].strip()
            raise FailedTryError(f"A commit skipped its checks, and they fail:\n{shown}")
    work.save(commit=work.git("rev-parse", "HEAD").strip())


def _merge(work):
    """Move the feature branch to the ticket's last commit. Return False when it has other work.

    Git itself refuses this when it would touch files that the user has not committed.
    """
    feature, ticket = (f"refs/heads/{name}" for name in (work.feature, work.ticket["branch"]))
    if not build.is_ancestor(work.folder, feature, ticket):
        return False
    Work(work.common_dir, work.feature, work.id)  # It could be cancelled in the meantime.
    place = spec.worktrees(work.common_dir).get(work.feature)
    command = ["fetch", "-q", ".", f"{ticket}:{feature}"]
    if place:
        command = ["-C", place[0][len("worktree ") :], "merge", "-q", "--ff-only", ticket]
    made = subprocess.run(
        ["git", *command], cwd=work.folder, check=False, capture_output=True, text=True
    )
    if made.returncode and build.is_ancestor(work.folder, feature, ticket):
        raise StateError(
            f"The work is safe on the branch {work.ticket['branch']}, but it could not be merged. "
            "Stop, and report this. When the user has committed or moved the files that git names, "
            f"run the same command again. Git says: {made.stderr.strip()}"
        )
    return not made.returncode


def _take_in_others(work):
    """Merge what other tickets added to the feature branch into this ticket."""
    text = f"🔧 chore: take in the newest {work.feature}"
    before = work.git("rev-parse", "HEAD").strip()
    work.git("merge", "-q", "-m", text, f"refs/heads/{work.feature}", ok=(0, 1))
    both = work.git("diff", "--name-only", "--diff-filter=U").split("\n")[:-1]
    if both:
        raise StateError(
            f"Another ticket changed the same lines in {', '.join(both)}. Resolve that in the files, "
            "so that both tickets keep what they need. Then run `finish` again."
        )
    work.since = work.git("merge-base", "HEAD", f"refs/heads/{work.feature}").strip()
    head = work.git("rev-parse", "HEAD").strip()
    work.save(commit=head, tests=work.hashes(work.ticket.get("tests", {})))
    others = work.git("diff", "--name-only", before, "HEAD").splitlines()
    for folder, lock, command in build.installs(work.folder):
        if os.path.relpath(os.path.join(folder, lock), os.path.realpath(work.folder)) in others:
            build.install(folder, lock, command)


def new_packages(work, files):
    """Return the packages that the project did not ask for before."""
    added = []
    for file in files:
        name = os.path.basename(file)
        if name not in ("package.json", "pyproject.toml", "requirements.txt"):
            continue
        before = scans.git(work.folder, "show", f"{work.since}:{file}").stdout.decode()
        added += sorted(packages(name, work.read(file)) - packages(name, before))
    return added


def packages(name, text):
    if name != "package.json":
        return set(REQUIREMENT.findall(text))
    lists = json.loads(text or "{}")
    return {
        package
        for kind in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
        for package in lists.get(kind, {})
    }


def count_lines(work):
    """Return the lines that the work added and removed, with tests apart and lock files left out."""
    found = dict.fromkeys(("added", "removed", "tests_added", "tests_removed"), 0)
    for line in work.git("diff", "--numstat", "--no-renames", work.since, "HEAD").splitlines():
        added, removed, file = line.split("\t")
        if added != "-" and os.path.basename(file) not in scans.LOCK_FILES:
            kind = "tests_" if TEST_FILE.search(file) else ""
            found[f"{kind}added"] += int(added)
            found[f"{kind}removed"] += int(removed)
    return found


def _count_try(work, reason):
    """Store a failed try, so that a restart does not forget it. Return what to show."""
    number = work.ticket.get("tries", 0) + 1
    if number < TRIES:
        work.save(tries=number)
        return f"{reason}\nThis was try {number} of {TRIES}."
    work.save(tries=number, stopped=f"{TRIES} tries failed. The last one: {str(reason)[-1000:]}")
    log.add(work.common_dir, work.feature, "stop ticket", "failed", str(reason), work.id)
    return (
        f"{reason}\nThat was the last try, and the ticket is stopped. Change nothing more. Report "
        "the cause as far as you know it, and what you tried."
    )


def main(action, ticket_id, feature, *names):
    """Return the exit code: 1 when the helper has something to repair or report."""
    common_dir = spec.place(os.getcwd())[0]
    feature = state.find(common_dir, "", feature)
    work = Work(common_dir, feature, ticket_id, re.findall(r"[^\s,]+", " ".join(names)))
    if action == "brief":
        print(brief(work))
    elif action == "code":
        print(take_over(work))
    elif action == "test":
        passed, shown = run_tests.run_tests(work.folder, work.since)
        print(shown)
        return 0 if passed else 1
    elif action == "red":
        why = "" if work.turn != "judge" or sys.stdin.isatty() else sys.stdin.read()
        print(build.logged(common_dir, feature, ticket_id, "check new tests", red, work, why))
    elif action == "finish":
        message = "" if sys.stdin.isatty() else sys.stdin.read()
        try:
            print(
                build.logged(common_dir, feature, ticket_id, "try to finish", finish, work, message)
            )
        except FailedTryError as reason:
            print(_count_try(work, reason))
            return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(*sys.argv[1:]))
    except (StateError, scans.NotRunError) as reason:
        print(reason)
        sys.exit(1)
