"""The saved state of a project: one JSON file, shared by all git worktrees of the repo.

    {<feature name>: {
        "branch": "feat/<name>",  # Missing when an older buildmax opened it: its branch is its name.
        "step": "spec" | "build" | "ship",
        "approved": {<part of the spec>: <its text>},  # Only when the user approved the spec.
        "built": {<criterion>: <its text>},
        "main": <the branch where the feature began>,
        "small": <the steps of the testing guide>,  # Only of a small change, which has no spec.
        "tickets": {<id>: {
            "status": "todo" | "building" | "done",
            "branch": ..., "base": ...,  # `base` is the commit where the ticket's own work begins.
            "red": {<criterion>: <its text>},  # Its tests failed before the code existed.
            "tests": {<file>: <git's hash of it>},  # The test files at that moment.
            "turn": "code" | "disputed" | "judge",  # Of a large ticket, after its tests failed.
            "changes": [<which tests changed after that, and why>],
            "message": <the commit message>,
            "gate": {"name", "names", "code"},  # The check that stopped it last, and what it saw.
            "passes": {<check>: {"code", "why"}},  # The user let this code past it.
            "tries": <failed ones>, "stopped": <why>,
            "begun": [<criterion and turn of each helper that did not finish yet>]}},  # T1 builds, and R1 repairs findings.
        "review": {
            "rounds": <finished ones>, "commit": <the one that the last round looked at>,
            "findings": {<id>: {
                "text": ..., "test": <the reviewer's, which failed>,
                "criteria": <of a failed acceptance test ACC-1.1, or failed step TRY-1.1>,
                "fix": <it is repaired also after round two>, "accepted": <why>,
                "commit": <with this code>, "what": <in short, what a check before the pull request
                found>, "waits": <for the user>, "fingerprint", "there": <of a secret>}}},
        "risky": [<files behind critical journeys, API contracts and stored data>],
        "preview": {
            "commit": ..., "number": ..., "url": ...,
            "folder": <the throwaway copy on this computer>,
            "process": [<number>, <when it started>] | None,
            "covers": {<criterion>: <its text>}, "tested": [<what only tests show>],
            "steps": [{"do", "see", "covers", "mark": "passed" | "failed" | None, "comment"}],
            "outcome": "accepted" | "failed" | None,  # What the user said.
            "affected": [<criteria that changed since>], "reached": <by this commit>},
        "entry": {"text": <the changelog entry>, "commit": <what it describes>},
        "numbered": [<commits of buildmax that only gave a tool its next version number>],
        "release": {  # From the merge on, which is the step "ship".
            "lines": [<what was checked and let pass, for the end>],
            "before": <what the host said before the merge, see hosts.py>,
            "merging": <the number of the process that began the merge>,
            "commit": <the merged main branch>, "address": <of the live app>, "tag": ...,
            "restored": <whether the user brought the version before back>},
        "progress": {  # Of the stage that the user sees, see progress.py.
            "stage": "spec" | "build" | "ship",  # Ship begins when the user accepts the preview.
            "best": <the highest percentage that was shown>,
            "worked": <seconds of work until the clock stopped last>,
            "since": <when it started again>,  # Only while work goes on.
            "marks": <how many times 5 minutes of work were shown, by the timer or the watch>,
            "claude": <the process number of the Claude Code that works on it, if that is known>,
            "step": <the one that comes now>,
            "now": <what a script does>, "process": <the number of that script's process>,
            "waits": <what buildmax needs from the user>, "finished": True}}}  # Only when so.

Each open feature has its own entry, which goes when it is shipped. An older copy of this code can read the file too (see prek.py),
so a new key is fine, and a new step or status is not.
"""

import fcntl
import json
import os
from contextlib import contextmanager


class StateError(Exception):
    """The saved state cannot be used as asked. The message is meant for the user."""


def common_dirs(path):
    """Yield the shared git folder of each repo that contains `path`, innermost first.

    Reads git's documented file layout instead of running git, to keep the guard hook fast.
    """
    folder = os.path.realpath(path)
    while True:
        git = os.path.join(folder, ".git")
        if os.path.isfile(git):  # A worktree or submodule: the file names the real git folder.
            with open(git) as file:
                git = os.path.join(folder, file.read().strip()[len("gitdir: ") :])
            shared = os.path.join(git, "commondir")
            if os.path.exists(shared):
                with open(shared) as file:
                    git = os.path.join(git, file.read().strip())
        if os.path.isdir(git):
            yield os.path.realpath(git)
        parent = os.path.dirname(folder)
        if parent == folder:
            return
        folder = parent


def load(common_dir):
    """Return all open features by name, empty when there are none."""
    path = _path(common_dir)
    try:
        with open(path, encoding="utf-8") as file:
            state = json.load(file)
        _check(state)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise StateError(
            f"The buildmax state in {path} cannot be used: {error}. "
            "Nothing was changed. Repair the file, or delete it to forget every open feature."
        ) from error
    return state


def create(common_dir, feature, **more):
    """Open a feature at the spec step."""
    with _lock(common_dir):
        state = load(common_dir)
        if feature in state:
            raise StateError(f"The feature {feature} is already open.")
        state[feature] = {"step": "spec", "tickets": {}, **more}
        _save(common_dir, state)


def branch_of(feature, saved):
    """Return the branch of a feature, from its name and its saved entry."""
    return saved.get("branch", feature)


def owner(common_dir, branch):
    """Return the feature that a branch belongs to, and its ticket when it is a ticket's branch."""
    features = load(common_dir)
    for feature, saved in features.items():
        for ticket_id, ticket in reversed(list(saved["tickets"].items())):  # A repair is later.
            if ticket.get("branch") == branch:
                return feature, ticket_id
    for feature, saved in features.items():
        if branch_of(feature, saved) == branch:
            return feature, None
    return branch, None


def find(common_dir, branch, name=""):
    """Return the open feature that a command is about: by its name, by this branch, or the only one."""
    features = load(common_dir)
    if not features:
        raise StateError("No feature is open. /buildmax:spec opens one.")
    found = name or owner(common_dir, branch)[0]
    if found in features:
        return found
    if len(features) == 1 and not name:
        return next(iter(features))
    raise StateError(
        f"Which feature do you mean? Open are: {', '.join(features)}. "
        "Give the same command again, with one of these names."
    )


def close(common_dir, feature):
    """Forget a feature that is shipped. Its log stays."""
    with _lock(common_dir):
        state = load(common_dir)
        state.pop(feature, None)
        _save(common_dir, state)


@contextmanager
def change(common_dir, feature):
    """Yield one open feature to be modified, and save it when the block ends without an error."""
    with _lock(common_dir):
        state = load(common_dir)
        if feature not in state:
            raise StateError(f"The feature {feature} is not open.")
        yield state[feature]
        try:
            _check(state)
        except ValueError as error:
            raise StateError(f"The new buildmax state was not saved: {error}.") from error
        _save(common_dir, state)


def _path(common_dir):
    return os.path.join(common_dir, "buildmax", "state.json")


def _check(state):
    try:
        for feature in state.values():
            if feature["step"] not in ("spec", "build", "ship"):
                raise ValueError(f"unknown step {feature['step']!r}")
            for ticket_id, ticket in feature["tickets"].items():
                if ticket["status"] not in ("todo", "building", "done"):
                    raise ValueError(f"unknown status {ticket['status']!r} of ticket {ticket_id}")
                if ticket["status"] == "building" and not (ticket["branch"] and ticket["base"]):
                    raise ValueError(f"ticket {ticket_id} has no branch or base")
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"a part is missing or malformed ({error!r})") from error


@contextmanager
def _lock(common_dir):
    # The system drops the lock when the process ends, also when it is killed.
    os.makedirs(os.path.dirname(_path(common_dir)), exist_ok=True)
    with open(_path(common_dir) + ".lock", "w") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


def _save(common_dir, state):
    # Written beside the old file and swapped in whole, so a reader never sees half a file.
    path = _path(common_dir)
    with open(path + ".new", "w", encoding="utf-8") as file:
        json.dump(state, file, indent=2)
        file.flush()
        os.fsync(file.fileno())
    os.replace(path + ".new", path)
