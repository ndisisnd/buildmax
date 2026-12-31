"""The tickets of an open build: the split of the spec, a folder for each, and how to pick up again.

The /buildmax:build skill runs this file. Ticket T1 of the feature `csv-export` is built on the
branch `csv-export-T1`.
"""

import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import log, results, spec, state
from buildmax.scans import git
from buildmax.state import StateError, change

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


def start_build(common_dir, feature, split):
    """Record the tickets that the approved spec was split into."""
    with change(common_dir, feature) as current:
        if current["step"] != "spec":
            raise StateError(f"A build starts from the spec step, not from {current['step']}.")
        parts = check_spec(common_dir, feature).parts
        try:
            tickets, problems = _tickets(parts, split)
        except (KeyError, TypeError, AttributeError) as error:
            raise StateError(f"The split is not in the format of the example: {error!r}") from None
        if problems:
            raise StateError("\n- ".join(["The split has problems. Repair them:", *problems]))
        current["step"] = "build"
        current["tickets"] = tickets
    log.add(common_dir, feature, "split spec", "passed", show(tickets))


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


def _tickets(parts, split):
    """Return the tickets by ID, and the problems of the split."""
    criteria = {name: part.split(" | ")[0] for name, part in parts.items() if "." in name}
    criteria = {name: severity for name, severity in criteria.items() if severity != "Retired"}
    core = re.search(r"Journey: ?critical", parts["objective"])
    tickets, problems, homes = {}, [], {name: [] for name in criteria}
    for number, ticket in enumerate(split, 1):
        id, own, rule, why = f"T{number}", ticket["criteria"], ticket["rule"], ticket["why"].strip()
        if not own:
            problems.append(f"{id}: it has no criteria.")
        for name in own:
            if name in homes:
                homes[name].append(id)
            else:
                problems.append(f"{id}: {name} is not a criterion of the spec.")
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


def start_ticket(common_dir, feature, ticket_id):
    """Return the folder of a ticket, which has its branch and packages. Safe to run again."""
    ticket = state.load(common_dir)[feature]["tickets"].get(ticket_id)
    if not ticket:
        raise StateError(f"The feature {feature} has no ticket {ticket_id}.")
    if ticket["status"] == "done":
        raise StateError(f"Ticket {ticket_id} is already done.")
    where = (common_dir, feature, ticket_id)
    return _logged(*where, "start ticket", _start, *where)


def _start(common_dir, feature, ticket_id):
    tickets = state.load(common_dir)[feature]["tickets"]
    waits = [other for other in tickets[ticket_id]["after"] if tickets[other]["status"] != "done"]
    if waits:
        raise StateError(f"Ticket {ticket_id} waits for {', '.join(waits)}.")
    branch = f"{feature}-{ticket_id}"
    # Beside the project, where git, the linters and the tests of the project do not look.
    folder = os.path.join(f"{os.path.dirname(common_dir)}-tickets", branch)
    commits = _git(common_dir, "rev-list", f"{_ref(feature)}..{_ref(branch)}")
    recorded = tickets[ticket_id]["status"] == "building" and commits.returncode == 0
    if recorded and os.path.isdir(folder):
        return folder
    if commits.stdout and not recorded:
        raise StateError(
            f"The branch {branch} exists already and holds work that is not part of this build. "
            f"Rename it with `git branch -m {branch} <new name>`, then try again."
        )
    _add_folder(common_dir, feature, branch, folder, recorded)
    for part in _installs(folder):
        _logged(common_dir, feature, ticket_id, "install packages", _install, *part)
    # Recorded last, so that a start that failed or was interrupted begins again.
    if not recorded:
        with change(common_dir, feature) as current:
            base = _git(common_dir, "rev-parse", _ref(branch)).stdout.strip()
            current["tickets"][ticket_id].update(status="building", branch=branch, base=base)
    return folder


def _add_folder(common_dir, feature, branch, folder, recorded):
    """Make the worktree, or go on with the one that an interrupted start left."""
    known = spec.worktrees(common_dir).get(branch, [""])
    if known[0] == f"worktree {folder}" and not os.path.exists(folder):
        _git(common_dir, "worktree", "remove", folder)  # Git forgets the folder that is gone.
        known = [""]
    if known[0] == f"worktree {folder}" and "locked initializing" not in known:
        made = _git(folder, "merge", "-q", "--ff-only", _ref(feature))
    elif recorded:
        made = _git(common_dir, "worktree", "add", "-q", folder, branch)
    else:  # -B also takes a branch that is there, which has no commits of its own.
        made = _git(common_dir, "worktree", "add", "-q", "-B", branch, folder, _ref(feature))
    if made.returncode:
        raise StateError(
            f"The folder {folder} could not be made. Git says: {made.stderr.strip()}\n"
            "If that folder exists already, look if it holds work, move it away, and try again."
        )


def _installs(folder):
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


def _install(folder, lock, command):
    try:
        result = subprocess.run(
            command.split(),
            cwd=folder,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
            text=True,
        )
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


def _logged(common_dir, feature, ticket_id, action, run, *args):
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


def finish_ticket(common_dir, feature, ticket_id):
    with change(common_dir, feature) as current:
        current["tickets"][ticket_id]["status"] = "done"


def resume(common_dir, feature):
    """Return the ids of the tickets that still need work, in order.

    First marks the tickets as done whose branch was merged into the feature branch by hand.
    """
    with change(common_dir, feature) as current:
        for ticket_id, ticket in current["tickets"].items():
            if ticket["status"] == "building" and _is_merged(
                common_dir, feature, ticket_id, ticket
            ):
                ticket["status"] = "done"
        return [id for id, ticket in current["tickets"].items() if ticket["status"] != "done"]


def _is_merged(common_dir, feature, ticket_id, ticket):
    tip = _git(common_dir, "rev-parse", "--verify", _ref(ticket["branch"]))
    if tip.returncode:
        raise StateError(
            f"Ticket {ticket_id} cannot be resumed: its branch {ticket['branch']} is gone, so "
            "it is not known if its work was merged. Finish the ticket, or start it again."
        )
    if tip.stdout.strip() == ticket["base"]:
        return False  # No commits of its own yet, although it is part of the feature branch.
    merged = _git(common_dir, "merge-base", "--is-ancestor", tip.stdout.strip(), _ref(feature))
    if merged.returncode > 1:
        raise StateError(f"The feature branch {feature} cannot be read: {merged.stderr.strip()}")
    return merged.returncode == 0


def _ref(branch):
    return f"refs/heads/{branch}"


def _git(folder, *args):
    return subprocess.run(["git", "-C", folder, *args], check=False, capture_output=True, text=True)


def _read(text):
    """Return the tickets from text like the example in the skill.

    It is not JSON, because Claude Code refuses a command with a brace before a quote.
    """
    tickets = []
    for block in re.split(r"\n\s*\n", text.strip()):
        try:
            ticket = {"after": "", **dict(line.split(": ", 1) for line in block.split("\n"))}
        except ValueError:
            raise StateError(f"This is not in the format of the example:\n{block}") from None
        for key in ("criteria", "after"):
            ticket[key] = re.findall(r"[^\s,]+", ticket.get(key, ""))
        tickets.append(ticket)
    return tickets


def main(action, *args):
    """Run `check [FEATURE]`, `split [FEATURE]` with tickets on stdin, or `start TICKET [FEATURE]`."""
    ticket_id = args[0] if action == "start" else None
    name = "".join(args[1:] if ticket_id else args).strip()
    common_dir, branch = spec.place(os.getcwd())
    feature = state.find(common_dir, branch, name)
    if ticket_id:
        print(start_ticket(common_dir, feature, ticket_id))
        return
    if action == "split":
        start_build(common_dir, feature, _read(sys.stdin.read()))
    current = state.load(common_dir)[feature]
    if current["step"] == "spec":
        print(f"Ready to split: {check_spec(common_dir, feature).path}")
    else:
        print(f"The tickets of {feature}:\n\n{show(current['tickets'])}")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except StateError as reason:
        print(reason)
