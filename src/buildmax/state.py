"""The saved state of a project: one JSON file, shared by all git worktrees of the repo.

    {"feature": <feature branch>, "step": "spec" | "build" | "ship",
     "tickets": {<id>: {"status": "todo" | "building" | "done", "branch": ..., "base": ...}}}

`base` is the commit where the ticket's own work begins.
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
    """Return the saved state, or None when no feature is open."""
    path = _path(common_dir)
    try:
        with open(path, encoding="utf-8") as file:
            state = json.load(file)
        _check(state)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise StateError(
            f"The buildmax state in {path} cannot be used: {error}. "
            "Nothing was changed. Repair the file, or delete it to give up this feature's state."
        ) from error
    return state


def create(common_dir, feature):
    """Open a feature, named by its branch, at the spec step."""
    with _lock(common_dir):
        current = load(common_dir)
        if current:
            raise StateError(f"The feature {current['feature']} is already open.")
        _save(common_dir, {"feature": feature, "step": "spec", "tickets": {}})


@contextmanager
def change(common_dir):
    """Yield the state to be modified, and save it when the block ends without an error."""
    with _lock(common_dir):
        state = load(common_dir)
        if state is None:
            raise StateError("No feature is open.")
        yield state
        try:
            _check(state)
        except ValueError as error:
            raise StateError(f"The new buildmax state was not saved: {error}.") from error
        _save(common_dir, state)


def _path(common_dir):
    return os.path.join(common_dir, "buildmax", "state.json")


def _check(state):
    try:
        if not isinstance(state["feature"], str):
            raise TypeError("the feature is not a branch name")
        if state["step"] not in ("spec", "build", "ship"):
            raise ValueError(f"unknown step {state['step']!r}")
        for ticket_id, ticket in state["tickets"].items():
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
