"""What only the user decides during a build. Only skills that the user starts run this file:

    decide.py cancel "[TICKET] [FEATURE]"
    decide.py retry "TICKET [FEATURE] [hint]"

For a finding of the review, such as REV-2.1, `retry` has it repaired, and `cancel` accepts it for
the reason that follows.

It always ends with success, because Claude Code would show a failed command as its own error.
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import build, log, show, spec, state
from buildmax.state import StateError, change


def cancel(common_dir, feature, ticket_id):
    """Stop one ticket, or the whole build. Every branch, folder and file stays as it is."""
    with change(common_dir, feature) as current:
        if current["step"] != "build":
            raise StateError(f"{feature} is not being built, so there is nothing to cancel.")
        tickets = current["tickets"]
        if ticket_id:
            _open_ticket(tickets, ticket_id)["stopped"] = "You cancelled it."
            hit = [ticket_id]
            waiting = [id for id, ticket in tickets.items() if ticket_id in ticket["after"]]
        else:
            hit = [id for id, ticket in tickets.items() if ticket["status"] != "done"]
            current.update(step="spec", tickets={})
        branches = [tickets[id]["branch"] for id in hit if tickets[id].get("branch")]
        left = build.to_build(current, current["approved"])
    if not ticket_id:
        show.close(common_dir, feature)
    shown = [f"Cancelled {f'ticket {ticket_id}' if ticket_id else 'the build'} of {feature}."]
    if branches:
        shown.append(f"Its work stays as it is, also what is not committed: {', '.join(branches)}.")
    if ticket_id:
        left = tickets[ticket_id]["criteria"]
        if waiting:
            shown.append(f"{', '.join(waiting)} waited for it, and will not be built either.")
    if left:
        shown.append(f"Not built: {', '.join(left)}. They stay in the spec.")
    again = f"/buildmax:retry {ticket_id}" if ticket_id else "/buildmax:build"
    shown.append(f"To go on later, type `{again}`. Finished tickets are not built again.")
    text = "\n".join(shown)
    log.add(common_dir, feature, "cancel", "passed", text, ticket_id)
    return text


def retry(common_dir, feature, ticket_id, hint):
    """Give a stopped ticket new tries, on the work that is there."""
    with change(common_dir, feature) as current:
        ticket = _open_ticket(current["tickets"], ticket_id)
        ticket.update(tries=0)
        ticket.pop("stopped", None)
        if ticket.get("branch") and not build.branch_exists(common_dir, ticket["branch"]):
            ticket.update(status="todo", branch=None)
    log.add(common_dir, feature, "try again", "passed", hint, ticket_id)
    return f"Ticket {ticket_id} can go on. The user's hint: {hint or 'none'}"


def judge(common_dir, feature, id, words, *, accept):
    """Record that the user accepts a finding of the review, or wants it repaired."""
    with change(common_dir, feature) as current:
        if id not in build.to_build(current):
            raise StateError(f"There is no open finding {id}.")
        if accept and not words:
            raise StateError(f"Give the reason too: `/buildmax:cancel {id} <reason>`")
        current["review"]["findings"][id].update({"accepted": words} if accept else {"fix": True})
    log.add(common_dir, feature, f"{'accept' if accept else 'repair'} finding", "passed", words, id)
    if accept:
        return f"Accepted {id} as it is, because {words}"
    return f"{id} can go on. The user's hint: {words or 'none'}"


def _open_ticket(tickets, ticket_id):
    if ticket_id not in tickets or tickets[ticket_id]["status"] == "done":
        raise StateError(f"There is no unfinished ticket {ticket_id or ''}.".replace(" .", "."))
    return tickets[ticket_id]


def main(action, text):
    try:
        common_dir, branch = spec.place(os.getcwd())
        found = re.match(
            r"\s*([TR]\d+\b|(?:REV|ACC|TRY)-\d+\.\d+)?\s*(\S*)\s*(.*)",
            text,
            re.IGNORECASE | re.DOTALL,
        )
        ticket_id, name, rest = (found[1] or "").upper(), found[2], found[3].strip()
        if name not in state.load(common_dir):
            name, rest = "", f"{name} {rest}".strip()
        feature = state.find(common_dir, branch, name)
        if "-" in ticket_id:
            print(judge(common_dir, feature, ticket_id, rest, accept=action == "cancel"))
        elif action == "retry":
            print(retry(common_dir, feature, ticket_id, rest))
        elif rest:
            print(f"Nothing was cancelled, because `{rest}` is not a ticket or an open feature.")
        else:
            print(cancel(common_dir, feature, ticket_id))
    except StateError as reason:
        print(reason)


if __name__ == "__main__":
    main(*sys.argv[1:])
