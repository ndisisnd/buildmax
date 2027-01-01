"""What a helper runs while it builds a ticket:

    helper.py brief | code | test | red | remove | finish | stuck TICKET FEATURE [CRITERION ...]

`brief` and `code` also take paths of files to start from, after the criteria.

`red` checks that the new tests fail before the code exists. `finish` reads a commit message from
stdin, checks and commits the work, and merges it into the feature branch. `stuck` stops the ticket,
for the reason on stdin. `remove` deletes the files on stdin, which nothing uses any more.

A large ticket has a helper for the tests and one for the code, who begins with `code` instead of
`brief`. From then on a change to those tests stops the merge, until a helper that the main thread
starts has judged it (see `_dispute`).
"""

import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import branches, build, checks, crash, journeys, log, run_tests, scans, spec, state
from buildmax.brief import brief
from buildmax.scans import TEST_FILE
from buildmax.state import StateError, change
from buildmax.work import Work

TRIES = 3
# Certain mistakes in a test file. A name that is not there yet is no mistake: the code adds it.
MISTAKE = re.compile(
    r"Transform failed|Parse failure|IndentationError|TabError"
    r"|SyntaxError(?!: The requested module)"
)
# A criterion, also one that is not in the ticket. Any other word after `brief` or `code` is a path.
CRITERION = re.compile(r"[A-Z][\w-]*[-.]\d+", re.IGNORECASE)
CONTENT = re.compile(r"\.(Passed|\(no files to check\)Skipped)$")


class FailedTryError(StateError):
    """The work was judged and is not good enough yet, which counts as a try."""


def begin(work, action):
    """Count a helper that ended without finishing as a failed try. Return what to show when that stops
    the ticket."""
    begun, turn = work.ticket.get("begun", []), "code" if action == "code" else work.turn
    own = [f"{name} {turn}" for name in work.criteria]
    work.save(begun=sorted({*begun, *own}))
    if set(own) & set(begun):
        shown = _count_try(work, "The helper before this one ended without finishing.")
        return shown if work.ticket.get("stopped") else ""
    return ""


def stop(work, why):
    """Stop the ticket at once, because the helper says that it cannot be done."""
    if not why.strip():
        raise StateError("Say on stdin why it cannot be done.")
    work.save(stopped=why.strip()[-1000:])
    log.add(work.common_dir, work.feature, "stop ticket", "failed", why.strip(), work.id)
    return "The ticket is stopped, and the user decides. Change nothing more, and report this."


def remove(work, files):
    """Delete files that git can bring back: committed, and unchanged since the ticket began."""
    files = [file.replace(f"{work.folder}/", "", 1) for file in files if file.strip()]
    base = work.ticket["base"]
    known = set(work.git("ls-tree", "-r", "--name-only", base).splitlines())
    known -= set(work.git("diff", "--name-only", "--no-renames", base).splitlines())
    for file in files:
        kept = file.startswith((".", spec.SPECS)) or "/." in file or file == "CHANGELOG.md"
        if kept or file not in known:
            raise StateError(
                f"Nothing was deleted, because {file} is hidden, a document of buildmax, not in git, "
                "or changed since this ticket began. Only the user can delete that."
            )
    for file in files:
        os.remove(os.path.join(work.folder, file))
    shown = f"Deleted: {', '.join(files)}"
    log.add(work.common_dir, work.feature, "delete files", "passed", shown, work.id)
    return f"{shown}. Name them in the commit message, as the other files that you changed."


def take_over(work, paths=()):
    """Begin the turn of the code helper of a large ticket, and return its brief."""
    if work.unproven():
        raise StateError(f"No failing test was seen yet for {', '.join(work.unproven())}.")
    if work.changed_tests():
        _dispute(work)
    work.save(turn="code")
    return brief(work, paths)


def _dispute(work):
    """Stop because the tests of a large ticket changed. Only build.py start ends this.

    This does not hold a helper that means to cheat: it can make the tests weaker through a file
    that is not a test, such as a setting of the test runner, or write into the saved state. But
    both go beyond its brief, and the second one asks the user.
    """
    work.save(turn="disputed")
    work.refuse(
        "changed tests",
        f"These tests changed after the test helper finished them: {', '.join(work.changed_tests())}"
        ". Stop, and report this. Another test helper now decides if the test was wrong.",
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
        work.refuse(
            "tests that fail first",
            "\n- ".join(["These pass before the code exists, so they prove nothing:", *passed])
            + "\nMake each one check what is not there yet, or take it out. Then run this again.",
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
        work.save(turn="code", late=False, begun=[])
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
    if work.small:
        from buildmax import small  # noqa: PLC0415 - it uses this module.

        small.need_test(work)
    if work.unproven() and not work.passes("tests that fail first"):
        work.refuse(
            "tests that fail first",
            f"No failing test was seen yet for {', '.join(work.unproven())}. Write it, and run `red`.",
        )
    changed = work.changed_tests()
    if work.large and changed and not work.passes("changed tests"):
        _dispute(work)
    late = work.ticket.get("late") and not work.passes("the size of the ticket")
    if work.large and (not work.turn or late):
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
    if bare and not work.passes("new packages"):
        work.refuse(
            "new packages",
            f"This adds a package without a reason: {', '.join(bare)}. Do without it, or add a line "
            f"to the commit message: `Package {bare[0]}: <why nothing else does it>`.",
        )
    checks.tidy(work.folder, set(files) & set(own) if work.whole else files)
    if work.merging:
        branches.install_changed(work.folder, "HEAD")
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
        current["tickets"][work.id].pop("begun", None)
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
        work.refuse(
            "the size of the ticket",
            f"{reason} So this ticket is large now. Your work is committed. Stop, and report this. "
            "Another helper strengthens the tests before the merge.",
        )


def _own_files(work, message):
    """Return the message, all changed files, and those to commit.

    Without tickets, the user can edit files in the same folder. So there the message names what the
    helper changed, and names apart what it did not.
    """
    if not work.whole or work.merging:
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


def test(work):
    """Run the related tests, and a critical journey when the ticket is about that."""
    passed, shown = run_tests.run_tests(work.folder, work.since)
    if any(name.startswith("JRN") for name in work.findings):
        try:
            wrong, more = journeys.check(checks.Commit(work.folder), work.feature)
        except scans.NotRunError as reason:  # The user is told before the pull request.
            wrong, more = "", str(reason)
        passed, shown = passed and not wrong, f"{shown}\n{wrong} {more}"
    return passed, shown


def _test(work):
    if work.passes("tests"):
        return
    before = len(log.rows(work.common_dir, work.feature))
    passed, shown = test(work)
    # An unreliable test does not stop a ticket, unless its repair is what the ticket is for.
    again = any(
        name in finding["text"]
        for row in log.rows(work.common_dir, work.feature)[before:]
        for _, name, *_ in row.get("unstable", ())
        for finding in work.findings.values()
    )
    if not passed or again:
        work.refuse("tests", shown, FailedTryError)


def _commit(work, message, own=(".",)):
    since = work.ticket.get("commit", work.ticket["base"])
    skipped = work.whole and work.git("rev-parse", "HEAD").strip() != since
    merging, passes = work.merging, work.passes("commit checks")
    if work.whole and not merging:
        work.git("reset", "-q")  # The user can have staged files of their own.
    if own:
        work.git("add", "-A", "--", *own)
    if passes and scans.secrets(work.folder, *scans.STAGED):
        raise StateError("There is a secret in this change, and a secret can never pass.")
    if merging or work.git("diff", "--cached", "--name-only"):
        # A merge has its own message already.
        source = ("--no-edit", "--cleanup=strip") if merging else ("-F", "-")
        source = (*source, "--no-verify") if passes else source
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
            work.refuse(
                "commit checks", f"The commit checks stopped this:\n{shown}", FailedTryError
            )
    if skipped and not passes and os.path.exists(os.path.join(work.folder, "prek.toml")):
        # Not undone as above, because without tickets a commit can also be the user's.
        command = ["prek", "run", "--from-ref", since, "--to-ref", "HEAD"]
        checked = scans.call(command, work.folder)
        if checked.returncode:
            shown = checked.stdout[-4000:].strip()
            shown = f"A commit skipped its checks, and they fail:\n{shown}"
            work.refuse("commit checks", shown, FailedTryError)
    work.save(commit=work.git("rev-parse", "HEAD").strip())


def _merge(work):
    """Move the feature branch to the ticket's last commit. Return False when it has other work."""
    feature, ticket = (f"refs/heads/{name}" for name in (work.feature, work.ticket["branch"]))
    if not branches.is_ancestor(work.folder, feature, ticket):
        return False
    Work(work.common_dir, work.feature, work.id)  # It could be cancelled in the meantime.
    made = branches.forward(work.common_dir, work.feature, ticket)
    if made.returncode and branches.is_ancestor(work.folder, feature, ticket):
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
    branches.install_changed(work.folder, before)


def new_packages(work, files):
    """Return the packages that the project did not ask for before."""
    added = []
    for file in files if not work.merging else ():  # Main has its own reasons.
        name = os.path.basename(file)
        if name not in ("package.json", "pyproject.toml", "requirements.txt"):
            continue
        before = scans.git(work.folder, "show", f"{work.since}:{file}").stdout.decode()
        added += sorted(scans.packages(name, work.read(file)) - scans.packages(name, before))
    return added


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


def _words(text):
    return re.findall(r"[^\s,]+", text)


def main(action, ticket_id, feature, *names):
    """Return the exit code: 1 when the helper has something to repair or report."""
    common_dir = spec.place(os.getcwd())[0]
    feature = state.find(common_dir, "", feature)
    starts = action in ("brief", "code")
    paths = [name for name in names if starts and not any(map(CRITERION.fullmatch, _words(name)))]
    own = _words(" ".join(name for name in names if name not in paths))
    work = Work(common_dir, feature, ticket_id, own)
    if starts:
        paths = [path.rstrip(",") for path in paths]
        stopped = begin(work, action)
        print(stopped or (take_over(work, paths) if action == "code" else brief(work, paths)))
        return 1 if stopped else 0
    if action == "stuck":
        print(stop(work, sys.stdin.read()))
    elif action == "remove":
        print(remove(work, sys.stdin.read().splitlines()))
    elif action == "test":
        passed, shown = test(work)
        print(shown)
        return 0 if passed else 1
    elif action == "red":
        why = "" if work.turn != "judge" or sys.stdin.isatty() else sys.stdin.read()
        print(branches.logged(common_dir, feature, ticket_id, "check new tests", red, work, why))
    elif action == "finish":
        message = "" if sys.stdin.isatty() else sys.stdin.read()
        try:
            print(
                branches.logged(
                    common_dir, feature, ticket_id, "try to finish", finish, work, message
                )
            )
        except FailedTryError as reason:
            print(_count_try(work, reason))
            return 1
    return 0


if __name__ == "__main__":
    crash.run(main, *sys.argv[1:], failed=1)
