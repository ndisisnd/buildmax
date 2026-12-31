"""The tickets of an open build, and how to pick up again after an interruption."""

import subprocess

from buildmax.state import StateError, change


def start_build(common_dir, ticket_ids):
    with change(common_dir) as state:
        if state["step"] != "spec":
            raise StateError(f"A build starts from the spec step, not from {state['step']}.")
        state["step"] = "build"
        state["tickets"] = {ticket_id: {"status": "todo"} for ticket_id in ticket_ids}


def start_ticket(common_dir, ticket_id, branch):
    """Record that work begins on `branch`, which must exist already."""
    with change(common_dir) as state:
        if state["tickets"][ticket_id]["status"] == "done":
            raise StateError(f"Ticket {ticket_id} is already done.")
        base = _git(common_dir, "merge-base", _ref(state["feature"]), _ref(branch))
        if base.returncode:
            raise StateError(f"Ticket {ticket_id} cannot start on {branch}: {base.stderr.strip()}")
        state["tickets"][ticket_id] = {
            "status": "building",
            "branch": branch,
            "base": base.stdout.strip(),
        }


def finish_ticket(common_dir, ticket_id):
    with change(common_dir) as state:
        state["tickets"][ticket_id]["status"] = "done"


def resume(common_dir):
    """Return the ids of the tickets that still need work, in order.

    First marks the tickets as done whose branch was merged into the feature branch by hand.
    """
    with change(common_dir) as state:
        for ticket_id, ticket in state["tickets"].items():
            if ticket["status"] == "building" and _is_merged(
                common_dir, state["feature"], ticket_id, ticket
            ):
                ticket["status"] = "done"
        return [id for id, ticket in state["tickets"].items() if ticket["status"] != "done"]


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
