"""The tickets of an open build: the split of the spec, a folder for each, and what comes next.

The /buildmax:build skill runs this file. Tickets are off unless the user turns them on. Then one
ticket stands for the whole feature, and its branch is the feature's own. With tickets on, ticket T1
of the feature `csv-export` is built on the branch `csv-export-T1`.
"""

import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import log, results, spec, state
from buildmax.scans import NotRunError, call, git
from buildmax.state import StateError, change

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT, HELPER, REVIEW = (
    f'python3 -I -S "{os.path.join(HERE, name)}"' for name in ("build.py", "helper.py", "review.py")
)
ADDING = Lock()  # Git cannot list its worktrees while it adds one.
ROUNDS = 2  # Of the review, for each feature.
SPLIT = os.path.join(spec.ROOT, "skills", "build", "split.md")
# What makes a ticket large besides a Critical criterion, as the split names it.
RULES = {
    "data": "It migrates, moves or deletes stored data.",
    "api": "It adds or changes an API contract that other code relies on.",
    "journey": "It changes code of the core journey.",
}
# How to install exactly what a lock file says, from the shared cache where possible.
INSTALLS = {
    "package-lock.json": "npm ci --prefer-offline --no-audit --no-fund --loglevel=error",
    "pnpm-lock.yaml": "pnpm install --frozen-lockfile --prefer-offline",
    "yarn.lock": "yarn install --frozen-lockfile",
    "bun.lock": "bun install --frozen-lockfile",
    "uv.lock": "uv sync --locked",
}


def start_build(common_dir, feature, split, files=()):
    """Record the tickets that the approved spec was split into, or without a split, one for all.

    `files` are the ones behind critical journeys, API contracts and stored data.
    """
    with change(common_dir, feature) as current:
        if current["step"] != "spec":
            raise StateError(f"A build starts from the spec step, not from {current['step']}.")
        parts = check_spec(common_dir, feature).parts
        left = to_build(current, parts)
        try:
            tickets, problems = (
                _tickets(left, parts["objective"], split)
                if split is not None
                else ({"T1": _whole(common_dir, feature, left)} if left else {}, [])
            )
        except (KeyError, TypeError, AttributeError) as error:
            raise StateError(f"The split is not in the format of the example: {error!r}") from None
        if problems:
            raise StateError("\n- ".join(["The split has problems. Repair them:", *problems]))
        current["step"] = "build"
        current.update(tickets=tickets, risky=list(files))
    log.add(common_dir, feature, "split spec", "passed", show(tickets))


def to_do(current):
    """Return the text of each approved criterion, and of each finding that the user did not accept."""
    findings = current.get("review", {}).get("findings", {})
    kept = {id: found["text"] for id, found in findings.items() if "accepted" not in found}
    return {**current["approved"], **kept}


def to_build(current, parts=None):
    """Return the text of what is not built yet, or that changed since: of these parts, or of all."""
    parts = parts or to_do(current)
    built = current.get("built", {})
    return {
        name: part
        for name, part in parts.items()
        if "." in name and not part.startswith("Retired |") and built.get(name) != part
    }


def _whole(common_dir, feature, left):
    """Return the one ticket of a build with tickets off. Its folder is the project itself."""
    folder = ticket_folder(common_dir, feature)
    refuse_uncommitted(folder)
    return {
        "status": "building",
        "title": "The whole feature",
        "criteria": list(left),
        "after": [],
        "size": "small",
        "reason": "Tickets are off.",
        "branch": feature,
        "base": _git(folder, "rev-parse", "HEAD").stdout.strip(),
        "started": time.time(),
    }


def refuse_uncommitted(folder):
    others = git(folder, "status", "--porcelain").stdout.decode().splitlines()
    if others:
        names = ", ".join(line[3:] for line in others)
        raise StateError(
            "buildmax works in this folder, and the tests run on all that is in it. "
            f"Commit these files or move them away first: {names}"
        )


def check_spec(common_dir, feature):
    """Refuse a spec that the user has not approved in full, or that ticket branches would miss."""
    found = spec.check(common_dir, feature)
    if found.problems:
        raise StateError(
            "\n- ".join(["The spec has problems. Repair them first:", *found.problems])
        )
    if found.waiting:
        waiting = spec.summary(found.parts, found.waiting)
        raise StateError(f"Type /buildmax:approve first. You have not approved:\n{waiting}")
    root = found.path[: -len(os.path.join(spec.SPECS, f"{feature}.md"))]
    needed = (os.path.relpath(found.path, root), "prek.toml", ".cook")
    missing = git(root, "status", "--porcelain", "--", *needed).stdout.decode().splitlines()
    if missing:
        names = ", ".join(line[3:] for line in missing)
        raise StateError(f"Commit {names} first, because tickets start from what is committed.")
    return found


def _tickets(parts, objective, split):
    """Return the tickets by ID, and the problems of the split."""
    criteria = {name: part.split(" | ")[0] for name, part in parts.items()}
    core = re.search(r"Journey: ?critical", objective)
    tickets, problems, homes = {}, [], {name: [] for name in criteria}
    for number, ticket in enumerate(split, 1):
        id, own, rule, why = f"T{number}", ticket["criteria"], ticket["rule"], ticket["why"].strip()
        if not own:
            problems.append(f"{id}: it has no criteria.")
        for name in own:
            if name in homes:
                homes[name].append(id)
            else:
                problems.append(f"{id}: {name} is not a criterion that is left to build.")
        # With only earlier tickets to wait for, there can be no circle.
        problems += [
            f"{id}: it cannot wait for {other}, which is not before it in the list. "
            "When two tickets need each other, make them one."
            for other in ticket["after"]
            if other not in tickets
        ]
        if rule not in (*RULES, "none"):
            problems.append(f"{id}: its rule must be one of {', '.join(RULES)}, none.")
        if not why:
            problems.append(f"{id}: say why the rule fits.")
        critical = [name for name in own if criteria.get(name) == "Critical"]
        large = [f"Critical criterion: {', '.join(critical)}."] if critical else []
        if rule in RULES:
            large.append(f"{RULES[rule]} {why}")
        # Only a Trivial criterion can have the test level none.
        elif core and not all(parts.get(name, "").endswith(" | none") for name in own):
            large.append("The spec calls its journey critical.")
        tickets[id] = {
            "status": "todo",
            "title": ticket["title"],
            "criteria": own,
            "after": ticket["after"],
            "size": "large" if large else "small",
            "reason": " ".join(large) or why,
        }
    return tickets, [*problems, *_misplaced(criteria, homes)]


def _misplaced(criteria, homes):
    """Name the criteria that are not in exactly one ticket, and the small ones that are apart."""
    areas = {}
    for name, ids in homes.items():
        if len(ids) != 1:
            yield f"{name} is in {'more than one' if ids else 'no'} ticket."
        elif criteria[name] in ("Minor", "Trivial"):
            areas.setdefault(name.split(".")[0], {})[name] = ids[0]
    for area in areas.values():
        if len(set(area.values())) > 1:
            yield f"{', '.join(area)} are Minor or Trivial in one area. Put them in one ticket."


def show(tickets):
    """Return the list of tickets for the user."""
    lines = []
    for id, ticket in tickets.items():
        lines.append(f"{id}. {ticket['title']}")
        lines.append(f"   {ticket['size'].capitalize()}: {ticket['reason']}")
        lines.append(f"   Criteria: {', '.join(ticket['criteria'])}")
        if ticket["after"]:
            lines.append(f"   Waits for: {', '.join(ticket['after'])}")
    return "\n".join(lines)


def next_steps(common_dir, feature, guide=None):
    """Start every ticket that can start, and return what the main thread does next.

    `guide` is the text of the user's testing guide, when the main thread has just written it.
    """
    waiting = resume(common_dir, feature)
    _remove_folders(common_dir, feature)
    current = state.load(common_dir)[feature]
    tickets = current["tickets"]

    def show_next(id):
        ticket = tickets[id]
        shown = f"{id}. {ticket['title']}: "
        if ticket.get("stopped"):
            other = f"change the spec first, or type `/buildmax:cancel {id}`"
            if id[0] == "R":
                finding = next(iter(_of(ticket, left)))
                other = f"accept a finding, as in `/buildmax:cancel {finding} <reason>`"
            return (
                f"{shown}stopped. {ticket['stopped']}\n   The user can type `/buildmax:retry {id} "
                f"<hint>`, or {other}."
            )
        waits = [other for other in ticket["after"] if tickets[other]["status"] != "done"]
        if waits:
            return f"{shown}waits for {', '.join(waits)}."
        try:
            start_ticket(common_dir, feature, id)
        except StateError as reason:
            return f"{shown}could not start. {reason}"
        ready = ticket["size"] == "large" and not unproven(ticket, _of(ticket, left))
        action = "code" if ready and ticket.get("turn") != "judge" else "brief"
        prompt = f"Run this first, and do what it prints: {HELPER} {action} {id} {feature}"
        agent = "the agent `buildmax:helper` with this prompt"
        if ticket.get("branch") != feature or id[0] == "R":
            return f"{shown}start {agent}:\n   {prompt}"
        return (
            "Read the spec, and split what is not built yet between as few helpers as make sense. "
            f"Start them one after the other, each time {agent}, and at its end only the IDs that "
            f"it builds:\n   {prompt} {' '.join(ticket['criteria'])}"
        )

    left = to_build(current)
    with ThreadPoolExecutor() as pool:  # Most of the time goes into installing packages.
        lines = list(pool.map(show_next, waiting))
    built = [name for name in current["approved"] if "." in name and name not in left]
    lines += [f"Built: {', '.join(built)}"] if built else []
    changes = [f"- {id}: {text}" for id in tickets for text in tickets[id].get("changes", [])]
    lines += ["Tests that changed after they failed:", *changes] if changes else []
    missing = [name for name in left if name in current["approved"]]
    lines += [f"Not built yet: {', '.join(missing)}"] if missing else []
    if missing and not waiting:
        lines.append(
            "These changed after the split, and are in no open ticket. To build them, the user types "
            "`/buildmax:cancel`, then `/buildmax:build`. Finished work is not built again."
        )
    if missing or waiting:
        return "\n".join(lines)
    return _review(common_dir, feature, current, lines, guide)


def _review(common_dir, feature, current, lines, guide):
    """Return what comes after the last ticket: a review, a repair, the user's choice, or the end."""
    review = current.get("review", {"rounds": 0, "findings": {}})
    findings, last = review["findings"], review["rounds"] >= ROUNDS
    still_open = [id for id in to_build(current) if id in findings]
    repair = [id for id in still_open if not last or findings[id].get("fix")]
    if repair:
        _add_repair(common_dir, feature, repair)
        return next_steps(common_dir, feature)
    if still_open:
        shown = [f"- {id} | {findings[id]['text']}" for id in still_open]
        return "\n".join(
            ["The review is over, and the user decides about each finding that is open:", *shown]
        ) + (
            f"\n`/buildmax:retry {still_open[0]}` has it repaired, and `/buildmax:cancel "
            f"{still_open[-1]} <reason>` accepts it as it is."
        )
    newer = ["all"]
    if "commit" in review:
        newer = changed_code(common_dir, review["commit"], _ref(feature))
    if newer and not last:
        return "\n".join(lines) + (
            f"\nAll is built. Round {review['rounds'] + 1} of the review: start the agent "
            "`buildmax:reviewer` with this prompt:\n   Run this first, and do what it prints: "
            f"{REVIEW} brief {feature}\nWhen it ends and nothing was recorded, start it once more. "
            "After that, stop, and tell the user."
        )

    def end(found):
        return f"accepted because {found['accepted']}" if "accepted" in found else "repaired"

    lines += [f"- {id} | {text}" for id, text in current["approved"].items() if "." in id]
    lines.append("Found after the build:" if findings else "The review found nothing.")
    lines += [
        f"- {id}, {end(found)}: {found['text'].rpartition(' | ')[0]}"
        for id, found in findings.items()
    ]
    if newer:
        lines.append(f"Changed after round two, tested, and not reviewed again: {', '.join(newer)}")
    from buildmax import preview  # noqa: PLC0415 - it uses this module.

    return preview.after_review(common_dir, feature, lines, guide)


def changed_code(common_dir, commit, other):
    """Return the files that differ between two commits, without documents."""
    places = ("--", ":!docs", ":!*README.md", ":!*CHANGELOG.md")
    return _git(common_dir, "diff", "--name-only", commit, other, *places).stdout.splitlines()


def note_affected(common_dir, current, commit, criteria):
    """Keep which criteria this work can affect, so that only their steps are checked again.

    When that is not known, `reached` stays behind, and every step is checked again.
    """
    preview = current.get("preview")
    findings = current.get("review", {}).get("findings", {})
    names = [findings.get(id, {"criteria": [id]}).get("criteria") for id in criteria]
    if preview and all(names) and not changed_code(common_dir, preview["reached"], commit[0]):
        affected = [*preview["affected"], *(name for each in names for name in each)]
        preview.update(reached=commit[1], affected=affected)


def _add_repair(common_dir, feature, findings):
    """Add one ticket for these findings, on the feature's own branch when tickets are off."""
    with change(common_dir, feature) as current:
        tickets = current["tickets"]
        ticket = {
            "status": "todo",
            "title": "Repairs",
            "criteria": findings,
            "after": [],
            "size": "small",
            "reason": "It changes only what was found after the build.",
        }
        if all(other.get("branch") == feature for other in tickets.values()):
            base = _git(common_dir, "rev-parse", _ref(feature)).stdout.strip()
            ticket.update(status="building", branch=feature, base=base, started=time.time())
        tickets[f"R{sum(id[0] == 'R' for id in tickets) + 1}"] = ticket


def start_ticket(common_dir, feature, ticket_id):
    """Return the folder of a ticket, which has its branch and packages. Safe to run again."""
    branch = state.load(common_dir)[feature]["tickets"][ticket_id].get("branch")
    folder = branch and ticket_folder(common_dir, branch)
    if folder and os.path.isdir(folder):
        return folder
    where = (common_dir, feature, ticket_id)
    return logged(*where, "start ticket", _start, *where, branch)


def _remove_folders(common_dir, feature):
    """Remove the folder of each merged ticket. Its branch stays, and so does work in the folder."""
    for ticket in state.load(common_dir)[feature]["tickets"].values():
        branch = ticket.get("branch")
        if ticket["status"] == "done" and branch and branch != feature:
            folder = ticket_folder(common_dir, branch)
            if os.path.isdir(folder):
                _git(common_dir, "worktree", "remove", folder)  # Git refuses when it is not clean.


def ticket_folder(common_dir, branch):
    """Return the folder of a ticket, or of the feature when that is its branch."""
    known = spec.worktrees(common_dir).get(branch)
    if known:
        return known[0][len("worktree ") :]
    # Beside the project, where git, the linters and the tests of the project do not look.
    return os.path.join(f"{os.path.dirname(common_dir)}-tickets", branch)


def _start(common_dir, feature, ticket_id, recorded):
    branch = recorded
    if not recorded:
        # A branch or folder with this name can hold work, such as that of a cancelled build.
        branch, number = f"{feature}-{ticket_id}", 1
        with ADDING:
            while not _is_free(common_dir, feature, branch):
                number += 1
                branch = f"{feature}-{ticket_id}-{number}"
    with ADDING:
        folder = ticket_folder(common_dir, branch)
        _add_folder(common_dir, feature, branch, folder, recorded)
    for part in installs(folder):
        logged(common_dir, feature, ticket_id, "install packages", install, *part)
    # Recorded last, so that a start that failed or was interrupted begins again.
    if not recorded:
        with change(common_dir, feature) as current:
            base = _git(common_dir, "rev-parse", _ref(branch)).stdout.strip()
            current["tickets"][ticket_id].update(
                status="building", branch=branch, base=base, started=time.time()
            )
    return folder


def _is_free(common_dir, feature, branch):
    """Return whether nothing is on this branch or in its folder, except an interrupted start."""
    if _git(common_dir, "rev-list", f"{_ref(feature)}..{_ref(branch)}").stdout:
        return False
    known = spec.worktrees(common_dir).get(branch, [])
    folder = os.path.join(f"{os.path.dirname(common_dir)}-tickets", branch)
    if not os.path.exists(folder):
        return not known or known[0] == f"worktree {folder}"
    clean = known[:1] == [f"worktree {folder}"] and "locked initializing" not in known
    return clean and not git(folder, "status", "--porcelain").stdout


def _add_folder(common_dir, feature, branch, folder, recorded):
    """Make the worktree, or go on with the one that an interrupted start left."""
    known = spec.worktrees(common_dir).get(branch, [""])
    if known[0] == f"worktree {folder}" and not os.path.exists(folder):
        _git(common_dir, "worktree", "remove", folder)  # Git forgets the folder that is gone.
        known = [""]
    if known[0] == f"worktree {folder}":
        made = _git(folder, "merge", "-q", "--ff-only", _ref(feature))
    elif recorded:
        made = _git(common_dir, "worktree", "add", "-q", folder, branch)
    else:  # -B also takes a branch that is there, which has no commits of its own.
        made = _git(common_dir, "worktree", "add", "-q", "-B", branch, folder, _ref(feature))
    if made.returncode:
        raise StateError(f"The folder {folder} could not be made. Git says: {made.stderr.strip()}")


def installs(folder):
    """Return the folder, lock file and command of each install that a ticket's folder needs."""
    try:
        with open(os.path.join(folder, ".cook", "stack.lock.json"), encoding="utf-8") as file:
            roots = [part["root"] for part in json.load(file)["parts"]]
    except FileNotFoundError:
        roots = ["."]
    found = {}
    for root in roots:
        # A part without a lock file of its own shares the one at the top.
        places = [
            (os.path.normpath(os.path.join(folder, base)), lock)
            for base in (root, ".")
            for lock in INSTALLS
        ]
        place = next((place for place in places if os.path.exists(os.path.join(*place))), None)
        if place:
            found[place] = (*place, INSTALLS[place[1]])
    return found.values()


def install(folder, lock, command):
    try:
        result = call(command.split(), folder)
        failed, output = result.returncode, result.stdout
    except OSError as error:
        failed, output = True, str(error)
    if failed:
        says = "\n".join(output.strip().splitlines()[:5])
        raise StateError(
            f"The packages could not be installed in {folder}. `{command}` says:\n{says}\n"
            f"Check the internet connection, and that {lock} is up to date. Then try again."
        )
    return command


def logged(common_dir, feature, ticket_id, action, run, *args):
    """Run a step of a ticket, log it with its duration, and return what it returned."""
    row = results.run_check(
        common_dir,
        feature,
        action,
        lambda: ("passed", run(*args)),
        worktree=None,
        files=[],
        settings=None,
        tool_version=None,
        ticket=ticket_id,
        reusable=False,
    )
    return row["detail"]


def unproven(ticket, criteria):
    """Return the criteria with a test level, of which no test was seen failing."""
    red = ticket.get("red", {})
    return [
        name
        for name, text in criteria.items()
        if not text.endswith(" | none") and red.get(name) != text
    ]


def _of(ticket, left):
    return {name: left[name] for name in ticket["criteria"] if name in left}


def finish_ticket(current, ticket_id, names=None):
    """Record which criteria are built. The ticket is done when they all are."""
    ticket = current["tickets"][ticket_id]
    ticket.pop("message", None)  # With tickets off, the next helper gives its own.
    built = current.setdefault("built", {})
    built.update({name: to_do(current)[name] for name in names or ticket["criteria"]})
    if not set(ticket["criteria"]) & set(to_build(current)):
        ticket["status"] = "done"


def resume(common_dir, feature):
    """Return the ids of the tickets that still need work, in order.

    First marks the tickets as done whose branch was merged into the feature branch by hand, and
    gives each other large ticket its next turn.
    """
    with change(common_dir, feature) as current:
        left = to_build(current)
        for id, ticket in current["tickets"].items():
            if ticket.get("branch") == feature and id[0] == "T":  # It follows the spec's changes.
                own = [name for name in left if name in current["approved"]]
                ticket.update(status="building" if own else "done", criteria=own)
            elif id[0] == "R" and not _of(ticket, left):  # The user accepted all of its findings.
                ticket["status"] = "done"
            if ticket.get("branch") == feature:
                continue
            if ticket["status"] != "building":
                continue
            tip = _git(common_dir, "rev-parse", "--verify", _ref(ticket["branch"])).stdout.strip()
            if not tip:
                ticket["stopped"] = (
                    f"Its branch {ticket['branch']} is gone, so it is not known if its work was "
                    "merged. Try again builds it anew."
                )
            elif tip != ticket["base"] and is_ancestor(common_dir, tip, _ref(feature)):
                finish_ticket(current, id)
            elif ticket.get("turn") == "disputed":  # The next helper judges the changed tests.
                ticket["turn"] = "judge"
            elif unproven(ticket, _of(ticket, left)):  # Also when the spec changed since.
                ticket.pop("turn", None)
        return [id for id, ticket in current["tickets"].items() if ticket["status"] != "done"]


def is_ancestor(folder, commit, other):
    found = _git(folder, "merge-base", "--is-ancestor", commit, other)
    if found.returncode > 1:
        raise StateError(f"Git could not compare {commit} and {other}: {found.stderr.strip()}")
    return found.returncode == 0


def branch_exists(common_dir, branch):
    return not _git(common_dir, "rev-parse", "--verify", _ref(branch)).returncode


def _ref(branch):
    return f"refs/heads/{branch}"


def _git(folder, *args):
    return subprocess.run(["git", "-C", folder, *args], check=False, capture_output=True, text=True)


def read_blocks(text, lists):
    """Return the blocks of lines such as `title: words` as dicts. These `lists` have several words.

    It is not JSON, because Claude Code refuses a command with a brace before a quote.
    """
    blocks = []
    for block in re.split(r"\n\s*\n", text.strip()):
        try:
            found = dict(line.split(": ", 1) for line in block.split("\n"))
        except ValueError:
            raise StateError(f"This is not in the format of the example:\n{block}") from None
        for key in lists:
            found[key] = re.findall(r"[^\s,]+", found.get(key, ""))
        blocks.append(found)
    return blocks


def main(action, name=""):
    """Run `check [FEATURE] [with | no tickets]` or `start FEATURE`, or one that reads from stdin:

    `split` the tickets, `steps` the user's testing guide, or `wrong` what the user found.
    """
    common_dir, branch = spec.place(os.getcwd())
    said = re.search(r"\b(with|no) tickets\b", name)
    feature = state.find(common_dir, branch, name.replace(said[0] if said else "", "").strip())
    if action == "split":
        blocks = read_blocks(sys.stdin.read(), ("criteria", "after", "files"))
        files = [file for block in blocks for file in block["files"]]
        start_build(common_dir, feature, [each for each in blocks if "title" in each], files)
    elif action == "check" and state.load(common_dir)[feature]["step"] == "spec":
        found = check_spec(common_dir, feature)
        left = to_build(state.load(common_dir)[feature], found.parts)
        setting = _git(common_dir, "config", "--bool", "buildmax.tickets").stdout
        if left and (said[1] == "with" if said else setting == "true\n"):
            with open(SPLIT, encoding="utf-8") as file:
                steps = file.read().replace("SCRIPT", SCRIPT).replace("FEATURE", feature)
            print(f"The spec: {found.path}\nLeft to build: {', '.join(left)}\n\n{steps}")
            return
        start_build(common_dir, feature, None)
    if action == "wrong":
        from buildmax import preview  # noqa: PLC0415 - it uses this module.

        print(preview.take_trouble(common_dir, feature, sys.stdin.read()))
        return
    tickets = state.load(common_dir)[feature]["tickets"]
    if action in ("check", "split") and any(
        ticket.get("branch") != feature for ticket in tickets.values()
    ):
        print(f"The tickets of {feature}:\n\n{show(tickets)}\n\nNext: {SCRIPT} start {feature}")
    else:
        print(next_steps(common_dir, feature, sys.stdin.read() if action == "steps" else None))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (StateError, NotRunError) as reason:
        print(reason)
