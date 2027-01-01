"""What only the user decides during a build. Only skills that the user starts run this file:

    decide.py cancel "[TICKET] [FEATURE]"
    decide.py retry "TICKET [FEATURE] [hint]"
    decide.py restore "[FEATURE]"

`cancel` with a reason lets something pass as it is: a finding such as REV-2.1, or the work of a
ticket that a check stopped. It holds only for that check and that code. `retry` has it repaired.

It always ends with success, because Claude Code would show a failed command as its own error.
"""

import os
import re
import signal
import sys
from contextlib import suppress

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import (
    branches,
    build,
    crash,
    helper,
    log,
    migrations,
    release,
    ship,
    show,
    spec,
    state,
)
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
            call = build.running_call(common_dir, feature)
            if call and current.get("release", {}).get("merging") == call:
                raise StateError(
                    f"Nothing was cancelled, because {feature} is being merged at this moment. buildmax "
                    "tells you in a moment how that ended."
                )
            if call:  # Else it could still open a preview or ship.
                with suppress(ProcessLookupError):
                    os.kill(call, signal.SIGTERM)
            if (
                current.get("preview", {}).get("outcome") == "accepted"
            ):  # So is the go-ahead to ship.
                current["preview"]["outcome"] = None
            current.update(step="spec", tickets={})
            current.pop("progress", None)  # Its timer ends, and the next build has a new clock.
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
        ticket.update(tries=0, begun=[])
        ticket.pop("stopped", None)
        if ticket.get("branch") and not branches.branch_exists(common_dir, ticket["branch"]):
            ticket.update(status="todo", branch=None)
    log.add(common_dir, feature, "try again", "passed", hint, ticket_id)
    return f"Ticket {ticket_id} can go on. The user's hint: {hint or 'none'}"


def judge(common_dir, feature, id, words, *, accept):
    """Record that the user accepts a finding of the review, or wants it repaired."""
    current = state.load(common_dir)[feature]
    finding = current.get("review", {}).get("findings", {}).get(id, {})
    if id not in build.to_build(current) and "waits" not in finding:
        raise StateError(f"There is no open finding {id}.")
    if accept and not words:
        raise StateError(f"Give the reason too: `/buildmax:cancel {id} <reason>`")
    if accept and id.startswith("SEC"):
        ship.allow_secret(common_dir, feature, id, words)
    if accept and finding.get("backup"):
        migrations.need_backup(words, id)
    # A review is not repeated, so there the user's word stays.
    commit = (
        None
        if id[:3] == "REV"
        else branches.head_of(common_dir, branches.ref(state.branch_of(feature, current)))
    )
    with change(common_dir, feature) as current:
        finding = current["review"]["findings"][id]
        finding.update({"accepted": words, "commit": commit} if accept else {"fix": True})
        if accept or finding.get("there", True):  # Else only the history has the secret.
            finding.pop("waits", None)
    log.add(common_dir, feature, f"{'accept' if accept else 'repair'} finding", "passed", words, id)
    if accept:
        return f"Accepted {id} as it is, because {words}"
    return f"{id} can go on. The user's hint: {words or 'none'}"


def let_pass(common_dir, feature, ticket_id, reason):
    """Finish a ticket past the check that stopped it, with the code that the check saw."""
    with change(common_dir, feature) as current:
        ticket = _open_ticket(current["tickets"], ticket_id)
        gate = ticket.get("gate")
        if not gate or " " not in reason:
            raise StateError(
                f"Nothing was cancelled. `/buildmax:cancel {ticket_id}` drops the ticket. With a "
                "reason of a few words, it lets the work pass a check that stopped it."
            )
        ticket.setdefault("passes", {})[gate["name"]] = {"code": gate["code"], "why": reason}
        ticket.pop("stopped", None)
    row = (f"{gate['name']}: {reason}", ticket_id)
    log.add(common_dir, feature, "let pass", "passed", *row)
    told = f"You let {ticket_id} pass the check of {gate['name']}, because {reason}"
    if not ticket.get("message"):  # It stopped before there was one to commit with.
        with change(common_dir, feature) as current:
            current["tickets"][ticket_id].update(tries=0, begun=[])
        return f"{told}\nA helper finishes it."
    try:
        shown = helper.finish(helper.Work(common_dir, feature, ticket_id, gate["names"]), "")
    except StateError as why:
        with change(common_dir, feature) as current:
            current["tickets"][ticket_id]["stopped"] = str(why)[-1000:]
        shown = f"Now something else stops it: {why}"
    return f"{told}\n{shown}"


def _open_ticket(tickets, ticket_id):
    if ticket_id not in tickets or tickets[ticket_id]["status"] == "done":
        raise StateError(f"There is no unfinished ticket {ticket_id or ''}.".replace(" .", "."))
    return tickets[ticket_id]


def main(action, text):
    try:
        common_dir, branch = spec.place(os.getcwd())
        found = re.match(
            r"\s*([TR]\d+\b|[A-Z]{3}-\d+\.\d+)?\s*(\S*)\s*(.*)",
            text,
            re.IGNORECASE | re.DOTALL,
        )
        ticket_id, name, rest = (found[1] or "").upper(), found[2], found[3].strip()
        if name not in state.load(common_dir):
            name, rest = "", f"{name} {rest}".strip()
        feature = state.find(common_dir, branch, name)

        def begin():
            return f"\n\nNext: {build.begin(common_dir, feature)}"

        if action == "restore":
            print(release.restore(common_dir, feature))
        elif "-" in ticket_id:
            print(judge(common_dir, feature, ticket_id, rest, accept=action == "cancel") + begin())
        elif action == "retry":
            print(retry(common_dir, feature, ticket_id, rest) + begin())
        elif ticket_id and rest:
            print(let_pass(common_dir, feature, ticket_id, rest) + begin())
        elif rest:
            print(f"Nothing was cancelled, because `{rest}` is not a ticket or an open feature.")
        else:
            go_on = f"\n\nNext: {build.go_on(feature)}" if ticket_id else ""
            print(cancel(common_dir, feature, ticket_id) + go_on)
    except StateError as reason:
        print(reason)


if __name__ == "__main__":
    crash.run(main, *sys.argv[1:])
