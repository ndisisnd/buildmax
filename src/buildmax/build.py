"""The tickets of an open build: the split of the spec, a folder for each, and what comes next.

The /buildmax:build skill runs this file. Tickets are off unless the user turns them on. Then one
ticket stands for the whole feature, and its branch is the feature's own. With tickets on, ticket T1
of the feature `csv-export` is built on the branch `feat/csv-export-T1`.
"""

import fcntl
import os
import re
import signal
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import crash, log, progress, spec, state
from buildmax.branches import (
    ask_git,
    changed_code,
    is_ancestor,
    ref,
    remove_folders,
    start_ticket,
    ticket_folder,
)
from buildmax.scans import git
from buildmax.state import StateError, change

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT, HELPER, REVIEW = (
    f'python3 -I -S "{os.path.join(HERE, name)}"' for name in ("build.py", "helper.py", "review.py")
)
GO_ON = (
    "run `{} start {}` alone, without `cd`, with the Bash tool and its `run_in_background`, and without "
    "a timeout, because it can take many minutes. Then end your turn. When you are told that it ended, "
    "read its output file with Read, and do what it says. Run it again in this way each time an agent "
    "has ended, until it tells you to stop. Every other command of build.py that it prints runs in the "
    "background too."
)
BUSY = (
    "buildmax works on {} already, in another command. When you started that one, end your turn, and do "
    "what it says when it has ended. Otherwise, such as after a restart, {}"
)
START_FILES = (
    "To a helper's command, add the paths of up to 8 files that matter most for its part, each in "
    "single quotes, such as 'app/[id]/page.tsx'. Put them on the same line, after a space, directly "
    "after its last word or the last ID: a new line would end the command. Add only paths, and only "
    "of files that you already know: never read code just for this. If you know none, add none."
)
ROUNDS = 2  # Of the review, for each feature.
SPLIT = os.path.join(spec.ROOT, "skills", "build", "split.md")
# What makes a ticket large besides a Critical criterion, as the split names it.
RULES = {
    "data": "It migrates, moves or deletes stored data.",
    "api": "It adds or changes an API contract that other code relies on.",
    "journey": "It changes code of the core journey.",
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


def go_on(feature):
    """Return what the main thread does next. No skill, because loading one can ask the user."""
    return GO_ON.format(SCRIPT, feature)


def begin(common_dir, feature):
    """Return the same when work begins or goes on, after the block and the timer.

    They come here, because the output of a command in the background is read only at its end.
    """
    from buildmax import show  # noqa: PLC0415 - only this needs it here.

    current = state.load(common_dir)[feature]
    preview = current.get("preview") or {"outcome": ""}
    if preview["outcome"] is None and not to_build(current) and show.is_open(preview):
        return go_on(feature)  # It still waits for the user, so nothing begins.
    shown = progress.work(common_dir, feature)
    return f"{shown}\nThen {go_on(feature)}" if shown else go_on(feature)


@contextmanager
def alone(common_dir, feature, *, wait=True):
    """Keep other calls of this script for the feature out, and yield whether this one may work.

    The system drops the lock when the process ends. Nothing else takes it: not the scripts of the
    agents, which build.py waits for, and not what the user types, which is never to wait for minutes.
    """
    with open(_call_path(common_dir, feature), "a+") as file:
        if not progress.take(file):
            if not wait:
                yield False
                return
            fcntl.flock(file, fcntl.LOCK_EX)
        file.truncate(0)
        file.write(str(os.getpid()))
        file.flush()
        # So that what was begun is cleaned up when the user cancels.
        before = signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
        try:
            yield True
        finally:
            signal.signal(signal.SIGTERM, before)


def running_call(common_dir, feature):
    """Return the process number of the call that works on the feature now, or None."""
    with open(_call_path(common_dir, feature), "a+") as file:
        if progress.take(file):
            return None
        file.seek(0)
        return int(file.read() or 0) or None


def _call_path(common_dir, feature):
    return os.path.join(common_dir, "buildmax", f"build-{feature}.lock")


def to_do(current):
    """Return the text of each approved criterion, and of each finding that is to be repaired."""
    findings = current.get("review", {}).get("findings", {})
    kept = {
        id: found["text"] for id, found in findings.items() if not {"accepted", "waits"} & {*found}
    }
    return {**current["approved"], **kept}


def is_let_pass(common_dir, feature, current, finding):
    """Return whether the user let this problem pass, for the code as it is now."""
    commit = finding.get("commit")
    return "accepted" in finding and not (
        commit and changed_code(common_dir, current, commit, ref(state.branch_of(feature, current)))
    )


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
    branch = state.branch_of(feature, state.load(common_dir)[feature])
    folder = ticket_folder(common_dir, branch)
    refuse_uncommitted(folder)
    return {
        "status": "building",
        "title": "The whole feature",
        "criteria": list(left),
        "after": [],
        "size": "small",
        "reason": "Tickets are off.",
        "branch": branch,
        "base": ask_git(folder, "rev-parse", "HEAD").stdout.strip(),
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
        raise StateError(
            "Ask the user to approve the spec first, in their own words or with "
            f"/buildmax:approve. Not approved yet:\n{waiting}"
        )
    root = spec.folder_of(common_dir, feature)
    needed = (*([found.path] if found.path else []), "prek.toml", ".cook")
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
    if state.load(common_dir)[feature]["step"] == "ship":
        from buildmax import release  # noqa: PLC0415 - it uses this module.

        return release.go_on(common_dir, feature)
    waiting = resume(common_dir, feature)
    remove_folders(common_dir, feature)
    current = state.load(common_dir)[feature]
    tickets = current["tickets"]

    def show_next(id):
        ticket = tickets[id]
        shown = f"{id}. {ticket['title']}: "
        if ticket.get("stopped"):
            let = f"`/buildmax:cancel {id} <reason>` to let the work pass as it is, "
            other = f"{let if 'gate' in ticket else ''}`/buildmax:cancel {id}` to drop it, or change the spec"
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
        own = state.branch_of(feature, current)
        if ticket.get("branch") != own or id[0] == "R" or "small" in current:
            return f"{shown}start {agent}:\n   {prompt}"
        return (
            "Read the spec, and split what is not built yet between as few helpers as make sense. "
            f"Start them one after the other, each time {agent}, and at its end only the IDs that "
            f"it builds:\n   {prompt} {' '.join(ticket['criteria'])}"
        )

    left = to_build(current)
    with ThreadPoolExecutor() as pool:  # Most of the time goes into installing packages.
        lines = list(pool.map(show_next, waiting))
    at_work = any(HELPER in line for line in lines)
    lines += [START_FILES] if at_work else []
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
    if at_work:
        return under(progress.work(common_dir, feature), lines)
    if missing or waiting:
        stopped = [id for id in waiting if tickets[id].get("stopped")]
        return under(_ask_about(common_dir, feature, stopped or waiting or missing), lines)
    return _review(common_dir, feature, current, lines, guide)


def under(block, lines):
    """Return these lines under what shows the progress, which is empty when there is nothing new."""
    return "\n".join([*([block] if block else []), *lines])


def _ask_about(common_dir, feature, names):
    return progress.wait(common_dir, feature, f"your decision about {', '.join(names)}")


def _review(common_dir, feature, current, lines, guide):
    """Return what comes after the last ticket: a review, a repair, the user's choice, or the end."""
    if "small" in current:
        from buildmax import small  # noqa: PLC0415 - it uses this module.

        larger = small.leave(common_dir, feature, current)
        if larger:
            reason = "a spec, because this is no small change"
            return under(progress.wait(common_dir, feature, reason), [larger])
    review = current.get("review", {"rounds": 0, "findings": {}})
    findings, last = review["findings"], review["rounds"] >= ROUNDS
    still_open = [id for id in to_build(current) if id in findings]
    repair = [id for id in still_open if not last or findings[id].get("fix")]
    if repair:
        _add_repair(common_dir, feature, repair)
        return next_steps(common_dir, feature)
    if still_open:
        shown = [f"- {id} | {findings[id]['text']}" for id in still_open]
        shown.insert(0, "The review is over, and the user decides about each finding that is open:")
        return under(_ask_about(common_dir, feature, still_open), shown) + (
            f"\n`/buildmax:retry {still_open[0]}` has it repaired, and `/buildmax:cancel "
            f"{still_open[-1]} <reason>` accepts it as it is."
        )
    newer = ["all"]
    if "commit" in review:
        newer = changed_code(
            common_dir, current, review["commit"], ref(state.branch_of(feature, current))
        )
    if newer and not last and "small" not in current:
        return under(progress.work(common_dir, feature), lines) + (
            f"\nAll is built. Round {review['rounds'] + 1} of the review: start the agent "
            "`buildmax:reviewer` with this prompt:\n   Run this first, and do what it prints: "
            f"{REVIEW} brief {feature}\nWhen it ends and nothing was recorded, start it once more. "
            "After that, stop, and tell the user."
        )

    def end(found):
        return f"accepted because {found['accepted']}" if "accepted" in found else "repaired"

    lines += [f"- {id} | {text}" for id, text in current["approved"].items() if "." in id]
    if findings or "small" not in current:
        lines.append("Found after the build:" if findings else "The review found nothing.")
    lines += [
        f"- {id}, {end(found)}: {found['text'].rpartition(' | ')[0]}"
        for id, found in findings.items()
    ]
    if newer and last:
        lines.append(f"Changed after round two, tested, and not reviewed again: {', '.join(newer)}")
    from buildmax import preview  # noqa: PLC0415 - it uses this module.

    return preview.after_review(common_dir, feature, lines, guide)


def note_affected(common_dir, current, commit, criteria):
    """Keep which criteria this work can affect, so that only their steps are checked again.

    When that is not known, `reached` stays behind, and every step is checked again.
    """
    preview = current.get("preview")
    findings = current.get("review", {}).get("findings", {})
    names = [findings.get(id, {"criteria": [id]}).get("criteria") for id in criteria]
    if (
        preview
        and all(names)
        and not changed_code(common_dir, current, preview["reached"], commit[0])
    ):
        affected = [*preview["affected"], *(name for each in names for name in each)]
        preview.update(reached=commit[1], affected=affected)


def _add_repair(common_dir, feature, findings):
    """Add one ticket for these findings, on the feature's own branch when tickets are off."""
    with change(common_dir, feature) as current:
        tickets = current["tickets"]
        branch = state.branch_of(feature, current)
        ticket = {
            "status": "todo",
            "title": "Repairs",
            "criteria": findings,
            "after": [],
            "size": "small",
            "reason": "It changes only what was found after the build.",
        }
        # Also where a conflict with the main branch waits in its folder.
        if findings[0].startswith("MRG") or all(
            other.get("branch") == branch for other in tickets.values()
        ):
            base = ask_git(common_dir, "rev-parse", ref(branch)).stdout.strip()
            ticket.update(status="building", branch=branch, base=base, started=time.time())
        tickets[f"R{sum(id[0] == 'R' for id in tickets) + 1}"] = ticket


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
        own_branch = state.branch_of(feature, current)
        for id, ticket in current["tickets"].items():
            # The one ticket of a build with tickets off follows the spec's changes.
            if ticket.get("branch") == own_branch and id[0] == "T":
                own = [name for name in left if name in current["approved"]]
                ticket.update(status="building" if own else "done", criteria=own)
            elif id[0] == "R" and not _of(ticket, left):  # The user accepted all of its findings.
                ticket["status"] = "done"
            if ticket.get("branch") == own_branch:
                continue
            if ticket["status"] != "building":
                continue
            tip = ask_git(common_dir, "rev-parse", "--verify", ref(ticket["branch"])).stdout.strip()
            if not tip:
                ticket["stopped"] = (
                    f"Its branch {ticket['branch']} is gone, so it is not known if its work was "
                    "merged. Try again builds it anew."
                )
            elif tip != ticket["base"] and is_ancestor(common_dir, tip, ref(own_branch)):
                finish_ticket(current, id)
            elif ticket.get("turn") == "disputed":  # The next helper judges the changed tests.
                ticket["turn"] = "judge"
            elif unproven(ticket, _of(ticket, left)):  # Also when the spec changed since.
                ticket.pop("turn", None)
        return [id for id, ticket in current["tickets"].items() if ticket["status"] != "done"]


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

    `split` the tickets, `steps` the user's testing guide, `wrong` what the user found, or `entry`
    the entry in the changelog.
    """
    common_dir, branch = spec.place(os.getcwd())
    said = re.search(r"\b(with|no) tickets\b", name)
    feature = state.find(common_dir, branch, name.replace(said[0] if said else "", "").strip())
    # Only `check` runs while the user waits, and in a skill it may take 2 minutes at most.
    preview = state.load(common_dir)[feature].get("preview") or {}
    ships = action == "wrong" and preview.get("outcome") == "accepted"
    with alone(common_dir, feature, wait=action != "check" and not ships) as free:
        if not free and ships:
            raise StateError(
                f"Nothing was recorded, because buildmax ships {feature} now. Tell the user: as long as "
                "it is not merged, `/buildmax:cancel` stops that, and `/buildmax:build` then opens the "
                "preview again. Otherwise say it again when the shipping has ended."
            )
        if not free:
            print(BUSY.format(feature, go_on(feature)))
            return
        step = state.load(common_dir).get(feature, {}).get("step")  # As the call before left it.
        if step is None or (step == "spec" and action not in ("check", "split")):
            raise StateError(
                f"{feature} is not being built now: it was shipped or cancelled, or never began. Stop. "
                "The user can type `/buildmax:build` to build it."
            )
        _run(action, common_dir, feature, said)


def _run(action, common_dir, feature, said):
    if action == "split":
        blocks = read_blocks(sys.stdin.read(), ("criteria", "after", "files"))
        files = [file for block in blocks for file in block["files"]]
        start_build(common_dir, feature, [each for each in blocks if "title" in each], files)
    elif action == "check" and state.load(common_dir)[feature]["step"] == "spec":
        found = check_spec(common_dir, feature)
        left = to_build(state.load(common_dir)[feature], found.parts)
        setting = ask_git(common_dir, "config", "--bool", "buildmax.tickets").stdout
        if left and found.path and (said[1] == "with" if said else setting == "true\n"):
            with open(SPLIT, encoding="utf-8") as file:
                steps = file.read().replace("SCRIPT", SCRIPT).replace("FEATURE", feature)
            print(f"The spec: {found.path}\nLeft to build: {', '.join(left)}\n\n{steps}")
            return
        start_build(common_dir, feature, None)
    if action == "wrong":
        from buildmax import preview  # noqa: PLC0415 - it uses this module.

        print(preview.take_trouble(common_dir, feature, sys.stdin.read()))
        return
    if action == "entry":
        from buildmax import changelog  # noqa: PLC0415 - it uses this module.

        changelog.take(common_dir, feature, sys.stdin.read())
    current = state.load(common_dir)[feature]
    tickets = current["tickets"]
    if (
        action in ("check", "split")
        and current["step"] == "build"
        and any(
            ticket.get("branch") != state.branch_of(feature, current) for ticket in tickets.values()
        )
    ):
        print(f"The tickets of {feature}:\n\n{show(tickets)}\n\nNext: {begin(common_dir, feature)}")
    elif action == "check" and (current["step"] == "ship" or not to_build(current)):
        # The acceptance tests, the preview and shipping can take longer than this command may.
        print(f"Next: {begin(common_dir, feature)}")
    else:
        guide = sys.stdin.read() if action == "steps" else None
        try:
            print(next_steps(common_dir, feature, guide))
        except Exception:
            if not guide:  # The main thread repairs what is wrong in a guide.
                block = progress.wait(common_dir, feature, "your help with what is said below")
                print(block, end="")
            raise


if __name__ == "__main__":
    crash.run(main, *sys.argv[1:])
