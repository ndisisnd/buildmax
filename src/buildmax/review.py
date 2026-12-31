"""What the reviewer of a finished feature runs, once for each of the two rounds:

    review.py brief FEATURE
    review.py report FEATURE COMMIT   # With the findings on stdin.

A finding without proof is refused here, and what a script can measure needs no reviewer. What comes
after a review is in build.py.
"""

import os
import re
import signal
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import branches, build, crash, log, run_tests, scans, spec, state
from buildmax.helper import MISTAKE
from buildmax.scans import TEST_FILE
from buildmax.state import StateError, change

KINDS = ("bug", "unused", "extra")
CODE = re.compile(r"\.([mc]?[jt]sx?|py)$")
LONGEST = 500  # Lines of a file with code.
SHOWN = 27000  # Characters. Claude Code cuts the output of a command after 30,000.


class Feature:
    """The commit of a finished feature, and what changed since the main branch or the last review."""

    def __init__(self, common_dir, feature, commit=None):
        self.current = current = state.load(common_dir)[feature]
        if current["step"] != "build":
            raise StateError(f"{feature} is not being built now. Stop, and report this.")
        self.folder = spec.folder_of(common_dir, feature)  # It says when the branch is not in use.
        self.commit = self.git("rev-parse", "--verify", f"{commit or 'HEAD'}^{{commit}}").strip()
        self.approved = current["approved"]
        self.review = current.get("review", {"rounds": 0, "findings": {}})
        last = self.review.get("commit")
        self.round = self.review["rounds"] + (last != self.commit)
        if self.round > build.ROUNDS:
            raise StateError(
                "This feature has had its two rounds of review. Stop, and report this."
            )
        self.base = branches.base_of(self.folder, feature, current, self.commit)
        self.changes = self._changes(self.base)
        if last and last != self.commit and branches.is_ancestor(self.folder, last, self.commit):
            # Without what came from the main branch in the meantime.
            newer = self._changes(last)
            self.changes = {file: newer[file] for file in newer if file in self.changes}

    def git(self, *args):
        result = scans.git(self.folder, "-c", "core.quotepath=off", *args)
        if result.returncode:
            raise StateError(f"Git could not do this. {result.stderr.decode().strip()}")
        return result.stdout.decode(errors="replace")

    def text(self, file, commit=None):
        """Return the text of a file in a commit, empty when it is not there."""
        found = scans.git(self.folder, "show", f"{commit or self.commit}:{file}")
        return found.stdout.decode(errors="replace")

    def _changes(self, since):
        """Return by file its changed text with the new line numbers, those numbers, and what went."""
        places = (*scans.EDITED, f":!{spec.SPECS}")
        diff = self.git("diff", "--no-renames", "--no-ext-diff", since, self.commit, "--", *places)
        found = {}
        for part in re.split(r"^diff --git .*\n", diff, flags=re.MULTILINE)[1:]:
            head, *hunks = re.split(r"^@@ -\S+ \+(\d+).*\n", part, flags=re.MULTILINE)
            file = re.findall(r"^(?:---|\+\+\+) [ab]/(.*?)\t?$", head, re.MULTILINE)[-1:]
            shown, touched, gone = [], set(), []
            for start, hunk in zip(hunks[::2], hunks[1::2]):
                number = int(start)
                for line in hunk.split("\n")[:-1]:
                    if line[0] == "-":
                        gone.append(line)
                        touched |= {number - 1, number}
                        shown.append(f"      {line}")
                    elif line[0] != "\\":
                        touched |= {number} if line[0] == "+" else set()
                        shown.append(f"{number:>5} {line}")
                        number += 1
                shown.append("")
            if file:
                found[file[0]] = ("\n".join(shown), touched, "\n".join(gone))
        return found


def brief(common_dir, feature):
    """Return what the reviewer looks at. How to report stands in its own text."""
    work = Feature(common_dir, feature)
    with change(common_dir, feature) as current:
        current["review"] = {**work.review, "started": time.time()}
    lines = [f"The project is in {work.folder}. Its tests and checks passed."]
    if work.round > 1:
        intro = (
            "This is the last round. Review only the change below, which was made for the findings "
            "of the first round. Report one again only if you prove that it is not solved:"
        )
        found = work.review["findings"].items()
        lines += ["", intro, *(f"- {id} | {each['text']}" for id, each in found)]
    lines += ["", "The approved spec (ID | severity | text | test level)"]
    lines += [f"- {name} | {part}" for name, part in work.approved.items()]
    lines += ["", "The change, with the line numbers of the new files"]
    left = SHOWN - len("\n".join(lines))
    # The code first, because it matters most when not all of it fits.
    files = sorted(work.changes, key=lambda file: bool(TEST_FILE.search(file)))
    for file in files:
        text, touched, _ = work.changes[file]
        shown = f"\n{file}\n{text}"
        if len(shown) > left:
            places = f"{min(touched, default=0)}-{max(touched, default=0)}"
            shown = f"{file} is too long to show. Look with Read at the lines {places}"
        left -= len(shown)
        lines.append(shown)
    command = f"{build.REVIEW} report {feature} {work.commit[:12]}"
    return "\n".join([*lines, "", f"Report with this command: {command} <<'EOF'"])


def report(common_dir, feature, commit, text):
    """Record the findings with proof, and those that scripts find. Return what to show."""
    blocks = re.split(r"^## (?=[^|\n]*\|)", text, flags=re.MULTILINE)[1:]
    if not blocks and text.strip().lower().rstrip(".") != "none":
        raise StateError("Report in the format that you got, or only the word `none`.")
    work = Feature(common_dir, feature, commit)
    found, refused = [], []
    if work.review.get("commit") != work.commit:  # Not when a refused finding comes again.
        found = [*_too_long(work), *_unreliable(work, log.rows(common_dir, feature))]
    for finding in map(_read, blocks):
        reason = next(_problems(work, finding), None)
        if reason:
            refused.append(f"Refused: {finding['head']}: {reason}")
            log.add(common_dir, feature, "refuse finding", "failed", refused[-1])
        else:
            text = f"{finding['severity']} | {finding['where']}: {finding['words']}"
            level = "unit or integration" if finding["kind"] == "bug" else "none"
            found.append({"text": f"{text} | {level}", "test": finding.get("test")})
    with change(common_dir, feature) as current:
        review = current["review"]
        known = {finding["text"] for finding in review["findings"].values()}
        number = 1 + sum(id.startswith(f"REV-{work.round}.") for id in review["findings"])
        found = {finding["text"]: finding for finding in found if finding["text"] not in known}
        new = {f"REV-{work.round}.{each}": one for each, one in enumerate(found.values(), number)}
        review["findings"].update(new)
        now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        review.update(rounds=work.round, commit=work.commit, time=now)
    for id, finding in new.items():
        log.add(common_dir, feature, "finding", "failed", f"{id} | {finding['text']}")
    seconds = round(time.time() - work.review.get("started", time.time()), 1)
    row = ("failed" if new else "passed", f"{len(new)} findings, {len(refused)} refused")
    log.add(common_dir, feature, "review", *row, None, seconds, round=work.round)
    return "\n".join([f"Recorded: {', '.join(new) or 'no findings'}.", *refused])


def _read(block):
    head, _, body = block.partition("\n")
    kind, severity, where = [*(cell.strip() for cell in head.split("|", 2)), ""][:3]
    words, *proof = re.split(r"^(test|steps|name):[ \t]*", body, maxsplit=1, flags=re.MULTILINE)
    finding = {"head": head, "kind": kind, "severity": severity, "where": where}
    if proof:
        finding[proof[0]] = proof[1].strip()
    if "steps" in finding:
        words += f"Steps: {finding['steps']}"
    return {**finding, "words": " ".join(words.split())}


def _problems(work, finding):
    """Yield why a finding is refused. The first reason is enough."""
    kind, name = finding["kind"], finding.get("name", "")
    if kind not in KINDS:
        yield f"The kind must be one of {', '.join(KINDS)}."
    if finding["severity"] not in ("Critical", "Major"):
        yield "Only Critical or Major problems count. Drop it."
    if not finding["words"]:
        yield "Say in one sentence what is wrong."
    place = re.fullmatch(r"(.+):(\d+)-(\d+)", finding["where"])
    if kind == "unused" and not place and not name:
        yield from _file_in_use(work, finding["where"])
        return
    if not place:
        yield "Name the place as file:first-last."
    file, first, last = place[1], int(place[2]), int(place[3])
    text = work.text(file).splitlines()
    if not 1 <= first <= last <= len(text):
        yield f"There are no lines {first}-{last} in {file}."
    lines = set(range(first, last + 1))
    changed = lines & work.changes.get(file, ("", set()))[1]
    if kind == "bug":
        # In round two also where a finding of round one was.
        earlier = any(f"| {file}:" in each["text"] for each in work.review["findings"].values())
        ours = changed or (work.round > 1 and earlier)
    else:  # Git can take an old line, such as a bracket, for a part of new code.
        ours = len(changed) * 2 > len(lines)
    if kind == "unused":
        whole = re.compile(rf"\b{re.escape(name)}\b")
        if not name or not whole.search("\n".join(text[first - 1 : last])):
            yield "`name:` must be the name that these lines define."
        yield from _uses(work, name, file, lines)
        # Old code counts too, when this feature took away its last use.
        ours = ours or any(whole.search(gone) for *_, gone in work.changes.values())
    if not ours:
        yield "This was there before this feature."
    if kind == "bug" and not finding.get("steps"):
        yield from _not_failing(work, *finding.get("test", "").partition("\n")[::2])


def _file_in_use(work, file):
    """Yield why a whole file is not left unused by this feature."""
    if file not in work.git("ls-tree", "-r", "--name-only", work.commit).splitlines():
        yield f"There is no file {file}. Give a path alone, or file:first-last."
    name = os.path.basename(file)
    if CODE.search(name):  # Imports leave out the ending.
        name = os.path.splitext(name)[0]
    yield from _uses(work, name, file, range(len(work.text(file).splitlines()) + 1))
    old = scans.git(work.folder, "cat-file", "-e", f"{work.base}:{file}").returncode == 0
    if old and not any(name in gone for *_, gone in work.changes.values()):
        yield "This was there before this feature."


def _uses(work, name, file, lines):
    places = (*scans.EDITED, ":!CHANGELOG.md")
    found = scans.git(work.folder, "grep", "-InwF", "-e", name, work.commit, "--", *places)
    found = found.stdout.decode(errors="replace")
    for use in found.splitlines():
        _, other, number, _ = use.split(":", 3)
        if not TEST_FILE.search(other) and (other != file or int(number) not in lines):
            yield f"It is used in {other}:{number}."


def _not_failing(work, file, code):
    """Run the reviewer's test in the project, take it away again, and yield why it is no proof."""
    if not code.strip():
        yield "It needs a failing test or steps, after `test:` or `steps:`."
    root = os.path.realpath(work.folder)
    path = os.path.join(root, file)
    inside = os.path.realpath(path) == path and path.startswith(root + os.sep)
    if not (inside and TEST_FILE.search(file) and "/." not in path[len(root) :]) or (
        os.path.exists(path) or not os.path.isdir(os.path.dirname(path))
    ):
        yield "`test:` must name a new test file, in a folder that is there."
    try:
        with open(path, "x", encoding="utf-8") as opened:
            opened.write(code)
        found = run_tests.run_files(work.folder, [file])
    finally:
        os.remove(path)
    failed = {test: reason for test, reason in found.items() if reason}
    for test, reason in failed.items():
        if test[1] in ("loading", test[0]) or MISTAKE.search(reason):
            yield f"The test did not load. {run_tests.short(reason)}"
    if not failed:
        yield "The test passes, so it does not show the bug."


def _too_long(work):
    """Yield the files with code that this feature made longer than the limit."""
    for file in work.changes:
        now, before = (len(work.text(file, at).splitlines()) for at in (work.commit, work.base))
        if CODE.search(file) and not TEST_FILE.search(file) and before <= LONGEST < now:
            words = f"This file has {now} lines. The limit is {LONGEST}."
            yield {"text": f"Major | {file}:1-{now}: {words} | none"}


def _unreliable(work, rows):
    """Yield the tests of this feature that the log calls flaky or dependent, as they are now."""
    for row in rows:
        for kind, name, file, content in row.get("unstable", ()):
            title = re.sub(r"\[.*", "", name.split(" > ")[-1])
            same = work.git("ls-tree", work.commit, "--", file).split()[2:3] == [content]
            old = title in work.text(file, work.base)
            if same and not old and row["time"] > work.review.get("time", ""):
                line = work.text(file).partition(title)[0].count("\n") + 1
                words = f"The log calls this test {kind}: {name}. It must pass each time and alone."
                yield {"text": f"Major | {file}:{line}-{line}: {words} | none"}


def main(action, feature, *commit):
    common_dir = spec.place(os.getcwd())[0]
    state.find(common_dir, "", feature)
    # Also when Claude Code stops this command, the reviewer's test is removed.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    if action == "brief":
        print(brief(common_dir, feature))
    else:
        print(report(common_dir, feature, *commit, sys.stdin.read()))


if __name__ == "__main__":
    crash.run(main, *sys.argv[1:], failed=1)
