"""The spec of a feature: opens the feature, checks its file, and finds what is not approved yet.

The /buildmax:spec skill runs this file. The spec of the feature `csv-export` is in
docs/specs/csv-export.md, on the branch `feat/csv-export`.
"""

import os
import re
import sys
from collections import namedtuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import crash, log, state
from buildmax.scans import git
from buildmax.state import StateError

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TEMPLATE = os.path.join(ROOT, "skills", "spec", "template.md")
SPECS = os.path.join("docs", "specs")
SECTIONS = ("Objective", "Requirements", "Out of scope", "Open questions")
COLUMNS = ["ID", "Severity", "Criterion", "Test"]
OBJECTIVE = {
    "For": (r"\S", "the user"),
    "North star": (r"\S", "the outcome for that user"),
    "Success signal": (r"\S", "what someone can see at the preview"),
    "Journey": (
        r"((not )?critical|none - \S.*)\s*$",
        "`critical`, `not critical`, or `none - ` and why there is none",
    ),
}
SEVERITIES = ("Critical", "Major", "Minor", "Trivial", "Retired")
TESTS = ("unit", "integration", "none")

# parts: the text of each part by its name. waiting: the names of those that need approval.
Checked = namedtuple("Checked", "path parts problems blocking waiting")


def open_feature(folder, name, **more):
    """Open a feature on the branch `feat/<name>`, and return the path of its spec."""
    common_dir, branch = place(folder)
    features = state.load(common_dir)
    known = features.get(name, {})
    if "small" in known and known["step"] != "ship":  # It turned out to need a spec.
        with state.change(common_dir, name) as current:
            current.update(step="spec", tickets={})
            del current["small"]
        log.add(common_dir, name, "open spec", "passed", "It goes on by the full route.")
        return spec_path(common_dir, name)
    check_name(features, name)
    current = state.owner(common_dir, branch)[0]
    if current in features:
        raise StateError(
            f"This branch belongs to the open feature {current}, and a new one starts from the "
            "main branch. Commit what is not committed here, switch to the main branch, try again."
        )
    if git(folder, "rev-parse", "-q", "--verify", "HEAD").returncode:
        raise StateError("This project has no commits yet. Make the first one, then try again.")
    own = f"feat/{name}"
    if branch != own:
        # What is not committed yet comes along, unchanged.
        made = git(folder, "switch", "-q", "-c", own)
        if made.returncode:
            raise StateError(f"The branch {own} was not made. {made.stderr.decode().strip()}")
    # The commit checks run from a copy, and an older one does not know this kind of branch.
    from buildmax import prek  # noqa: PLC0415 - it uses this module.

    prek.refresh(common_dir)
    main = {"main": branch} if branch not in ("", own) else {}
    state.create(common_dir, name, branch=own, **{**main, **more})
    log.add(common_dir, name, "open spec", "passed")
    return spec_path(common_dir, name)


def check_name(features, name):
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
        raise StateError("A feature's name has small letters, digits and single hyphens only.")
    if name in features:
        raise StateError(
            f"The feature {name} is open already. Change its spec on the branch "
            f"{state.branch_of(name, features[name])}."
        )


def place(folder):
    """Return the shared git folder and the current branch of the repo that contains `folder`."""
    common_dir = next(state.common_dirs(folder), None)
    if not common_dir:
        raise StateError("This folder is not inside a git repository.")
    return common_dir, git(folder, "symbolic-ref", "--short", "-q", "HEAD").stdout.decode().strip()


def spec_path(common_dir, feature):
    """Return the path of the spec in the worktree that has the feature's branch."""
    branch = state.branch_of(feature, state.load(common_dir).get(feature, {}))
    found = worktrees(common_dir).get(branch)
    if not found:
        raise StateError(f"The branch {branch} is not in use now. Run `git switch {branch}` first.")
    return os.path.join(found[0][len("worktree ") :], SPECS, f"{feature}.md")


def folder_of(common_dir, feature):
    """Return the folder that has the feature's branch."""
    return spec_path(common_dir, feature)[: -len(f"/{SPECS}/{feature}.md")]


def worktrees(common_dir):
    """Return by branch what git says about its worktree. The first line names the folder."""
    found = {}
    for entry in git(common_dir, "worktree", "list", "--porcelain").stdout.decode().split("\n\n"):
        lines = entry.split("\n")
        for line in lines:
            if line.startswith("branch refs/heads/"):
                found[line[len("branch refs/heads/") :]] = lines
    return found


def check(common_dir, feature):
    path = spec_path(common_dir, feature)
    current = state.load(common_dir)[feature]
    approved = current.get("approved", {})
    if "small" in current:  # What the user asked for is all there is.
        return Checked(None, approved, [], [], [])
    try:
        with open(path, encoding="utf-8-sig") as file:
            text = file.read()
    except FileNotFoundError:
        raise StateError(f"There is no spec yet in {path}. /buildmax:spec writes it.") from None
    except (OSError, ValueError) as error:
        raise StateError(f"The spec in {path} cannot be read: {error}") from error
    parts, problems, blocking = examine(text, approved)
    problems += _same_prefix(path, parts["title"])
    waiting = [name for name, part in parts.items() if approved.get(name) != part]
    return Checked(path, parts, problems, blocking, waiting)


def examine(text, approved):
    """Return the parts of a spec by name, its problems, and its questions that block.

    All text goes to one of the parts, so that nothing in the file escapes the approval.
    """
    lines, stories, problems = _read(text)
    parts = {name: _plain(" ".join(line for _, line in found)) for name, found in lines.items()}
    parts = {name: part for name, part in parts.items() if part}
    problems += [
        (0, f"The section `## {title}` is missing or empty.")
        for title in SECTIONS
        if not (stories if title == "Requirements" else title.lower() in parts)
    ]
    for story, criteria in stories.items():
        if "I want" not in parts.get(story, ""):
            problems.append((lines[story][0][0], f"{story} has no story: As a ..., I want ..."))
        if not criteria:
            problems.append((lines[story][0][0], f"{story} has no criteria."))
    if "objective" in parts:
        objective = "\n".join(line for _, line in lines["objective"])
        problems += [
            (lines["objective"][0][0], f"The objective needs a line `{key}: ` with {what}.")
            for key, (allowed, what) in OBJECTIVE.items()
            if not re.search(rf"^{key}:[ \t]*{allowed}", objective, re.MULTILINE)
        ]
    for name, before in approved.items():
        if name not in parts and "-" in name:
            reason = f"{name} was approved, and is gone. Put it back. To drop a criterion, set its "
            problems.append((0, reason + "severity to Retired and leave it there."))
        elif before.startswith("Retired |") and not parts[name].startswith("Retired |"):
            reason = f"{name} was retired. Give the new criterion the next free ID."
            problems.append((lines[name][0][0], reason))
    unanswered, blocking = _questions(lines.get("open questions", []))
    problems = sorted(problems + unanswered)
    return parts, [f"Line {line}: {why}" if line else why for line, why in problems], blocking


def _read(text):
    """Return the numbered lines of each part, the criteria of each story, and the problems."""
    found = re.search(r"^Prefix:[ \t]*([A-Z][A-Z0-9]*)[ \t]*$", text, re.MULTILINE)
    prefix = found[1] if found else "[A-Z][A-Z0-9]*"
    problems = []
    if not found:
        problems.append((0, "The spec needs a line `Prefix: ` with a short name in capitals."))
    with open(TEMPLATE, encoding="utf-8") as file:
        placeholders = set(re.findall("<[^>]+>", file.read()))

    section = name = "title"
    lines, stories = {name: []}, {}
    for number, line in enumerate(text.split("\n"), 1):
        problems += [
            (number, f"`{words}` is still the text of the template.")
            for words in placeholders
            if words in line
        ]
        if line.startswith("## "):
            section = name = line[3:].strip().lower()
            lines.setdefault(name, []).append((number, ""))
            if section not in map(str.lower, SECTIONS):
                problems.append((number, f"`{line.strip()}` is not a section of a spec."))
        elif section == "requirements" and line.startswith("### "):
            name = line[4:].split(" ")[0]
            lines.setdefault(name, []).append((number, line[4:]))
            if name in stories or not re.fullmatch(rf"{prefix}-\d+", name):
                problems.append((number, "This needs an ID of its own, such as `### CSV-1 Title`."))
            stories.setdefault(name, [])
        elif section == "requirements" and "|" in line.replace(r"\|", ""):
            cells = re.split(r"(?<!\\)\|", re.sub(r"^\||(?<!\\)\|$", "", line.strip()))
            cells = [_plain(cell) for cell in cells]
            if cells != COLUMNS and not all(re.fullmatch(":?-+:?", cell) for cell in cells):
                problems += [(number, why) for why in wrong_criterion(cells, name, lines)]
                lines[cells[0]] = [(number, " | ".join(cells[1:]))]
                stories.setdefault(name, []).append(cells[0])
        else:
            lines[name].append((number, line))
    return lines, stories, problems


def wrong_criterion(cells, story, known):
    if len(cells) != len(COLUMNS):
        yield (
            f"This row has {len(cells)} columns and not 4 columns: {', '.join(COLUMNS)}. "
            r"Write a | inside a sentence as `\|`."
        )
        return
    id, severity, sentence, test = cells
    if id in known:
        yield f"{id} is there twice."
    elif not re.fullmatch(re.escape(story) + r"\.\d+", id):
        yield f"The ID `{id}` does not fit here. It is the requirement's ID with a number, `{story}.1`."
    if severity not in SEVERITIES:
        yield f"{id} needs a severity: {', '.join(SEVERITIES)}."
    if sentence.count("SHALL") != 1:
        yield f"{id} needs one sentence with one SHALL."
    if severity != "Retired" and test not in TESTS:
        yield f"{id} needs a test level: {', '.join(TESTS)}."
    if test == "none" and severity in SEVERITIES[:3]:
        yield f"{id} needs a test, because only a Trivial criterion goes without."


def _questions(lines):
    """Return the problems of the open questions, and the questions that block."""
    questions = []
    for number, line in lines:
        if line.startswith("- ") or (line.strip() and not questions):
            questions.append((number, line.lstrip("- ")))
        elif questions:
            questions[-1] = (questions[-1][0], f"{questions[-1][1]} {line}")
    blocking = [_plain(question) for _, question in questions if "Blocking." in question]
    problems = [
        (number, "This question needs a line `Assumed: `, `Decided: ` or `Blocking.` under it.")
        for number, question in questions
        if _plain(question) != "None."
        and not re.search(r"(Assumed|Decided):\s*\S|Blocking\.", question)
    ]
    return problems, blocking


def _same_prefix(path, title):
    """Name the other specs with the same prefix, because their IDs would be the same."""
    prefix = re.search(r"Prefix: ?\S+", title)
    folder, own = os.path.split(path)
    for name in sorted(os.listdir(folder)):
        if prefix and name.endswith(".md") and name != own:
            with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as file:
                if prefix[0] in file.read().split("\n"):
                    yield f"The spec {name} has the same prefix. Choose another one."


def summary(parts, names):
    """Return a few lines that name these parts of a spec, the criteria by severity."""
    groups = {severity: [] for severity in (*SEVERITIES, "Text")}
    for name in names:
        severity = parts[name].split(" | ")[0]
        groups[severity if severity in SEVERITIES else "Text"].append(name)
    return "\n".join(f"- {group}: {', '.join(found)}" for group, found in groups.items() if found)


def _plain(text):
    return " ".join(text.split())


def _open(folder, name):
    """Open the feature, and return what the main thread needs to write its spec."""
    from buildmax import progress  # noqa: PLC0415 - it uses this module.

    path = open_feature(folder, name)
    common_dir = place(folder)[0]
    lines = [progress.work(common_dir, name, "written")]
    if os.path.exists(path):
        lines.append(f"Opened {name}. Its spec exists already: change {path}, and keep its IDs.")
    else:
        with open(TEMPLATE, encoding="utf-8") as file:
            lines.append(
                f"Opened {name}. Write its spec to {path}, in this format:\n\n{file.read()}"
            )
        kept = state.load(common_dir)[name].get("approved", {}).items()
        if kept:
            prefix = next(iter(kept))[0].split("-")[0]
            lines.append(f"The prefix is {prefix}. The user asked for this, so keep it as it is:")
            lines += [f"| {id} | {part} |" for id, part in kept]
    return "\n".join(filter(None, lines))


def _progress(common_dir, feature, found):
    """Return the block that fits what the check found."""
    from buildmax import progress  # noqa: PLC0415 - it uses this module.

    if state.load(common_dir)[feature]["step"] != "spec":
        return ""  # A spec that changes during its build does not end the build.
    if found.problems:
        return progress.work(common_dir, feature, "sound")
    if found.blocking:
        return progress.wait(common_dir, feature, "your answers")
    return progress.finish(common_dir, feature)


def main(action, name=""):
    folder = os.getcwd()
    if action == "open":
        print(_open(folder, name))
        return
    common_dir, branch = place(folder)
    feature = state.find(common_dir, branch, name)
    found = check(common_dir, feature)
    path = found.path
    if found.problems:
        shown = "\n- ".join([f"{path} has problems:", *found.problems])
    elif found.waiting:
        shown = f"{path} is sound. The user has not approved:\n" + summary(
            found.parts, found.waiting
        )
    else:
        shown = f"{path} is sound, and the user has approved all of it."
    if found.blocking:
        shown = "\n- ".join([f"{shown}\nOnly the user can answer:", *found.blocking])
    log.add(common_dir, feature, "check spec", "failed" if found.problems else "passed", shown)
    print("\n".join(filter(None, [_progress(common_dir, feature, found), shown])))


if __name__ == "__main__":
    crash.run(main, *sys.argv[1:])
