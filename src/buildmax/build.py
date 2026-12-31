"""The tickets of an open build, and how to pick up again after an interruption."""

import os
import subprocess

from buildmax import spec
from buildmax.scans import git
from buildmax.state import StateError, change


def start_build(common_dir, feature, ticket_ids):
    with change(common_dir, feature) as current:
        if current["step"] != "spec":
            raise StateError(f"A build starts from the spec step, not from {current['step']}.")
        _check_spec(common_dir, feature)
        current["step"] = "build"
        current["tickets"] = {ticket_id: {"status": "todo"} for ticket_id in ticket_ids}


def _check_spec(common_dir, feature):
    """Refuse a spec that the user has not approved in full, or that ticket branches would miss."""
    found = spec.check(common_dir, feature)
    if found.problems:
        raise StateError(
            "\n- ".join(["The spec has problems. Repair them first:", *found.problems])
        )
    if found.waiting:
        waiting = spec.summary(found.parts, found.waiting)
        raise StateError(f"Type /buildmax:approve first. You have not approved:\n{waiting}")
    folder, name = os.path.split(found.path)
    if git(folder, "status", "--porcelain", "--", name).stdout:
        raise StateError("The approved spec is not committed yet. Commit it first.")


def start_ticket(common_dir, feature, ticket_id, branch):
    """Record that work begins on `branch`, which must exist already."""
    with change(common_dir, feature) as current:
        if current["tickets"][ticket_id]["status"] == "done":
            raise StateError(f"Ticket {ticket_id} is already done.")
        base = _git(common_dir, "merge-base", _ref(feature), _ref(branch))
        if base.returncode:
            raise StateError(f"Ticket {ticket_id} cannot start on {branch}: {base.stderr.strip()}")
        current["tickets"][ticket_id] = {
            "status": "building",
            "branch": branch,
            "base": base.stdout.strip(),
        }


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
            "it is not known if its work was merged. Finish the ticket or start it on a new branch."
        )
    if tip.stdout.strip() == ticket["base"]:
        return False  # No commits of its own yet, although it is part of the feature branch.
    merged = _git(common_dir, "merge-base", "--is-ancestor", tip.stdout.strip(), _ref(feature))
    if merged.returncode > 1:
        raise StateError(f"The feature branch {feature} cannot be read: {merged.stderr.strip()}")
    return merged.returncode == 0


def _ref(branch):
    return f"refs/heads/{branch}"


def _git(common_dir, *args):
    return subprocess.run(
        ["git", f"--git-dir={common_dir}", *args], check=False, capture_output=True, text=True
    )
