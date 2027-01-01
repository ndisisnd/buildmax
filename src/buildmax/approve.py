"""Records that the user approves the spec. Only the /buildmax:approve skill runs this file.

The user types that command, or Claude starts the skill when the user says yes to a spec it showed.

It always ends with success, because Claude Code would show a failed command as its own error.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import branches, crash, log, spec, state


def approve(common_dir, feature):
    """Approve what is new or changed in the spec, and return what to tell the user."""
    found = spec.check(common_dir, feature)
    wrong = found.problems + [f"Not answered yet: {question}" for question in found.blocking]
    if not wrong and not found.waiting:
        if found.path:  # Else a small change, which has no spec.
            _commit(found.path, feature, "")
        return "Nothing to approve: you have approved this spec, and it did not change since."
    if wrong:
        shown = "\n- ".join(["Not approved, because the spec is not finished:", *wrong])
    else:
        shown = f"Approved the spec of {feature}:\n{spec.summary(found.parts, found.waiting)}"
        with state.change(common_dir, feature) as current:
            current["approved"] = found.parts
            for ticket in current["tickets"].values():  # The old text can have stopped one.
                if set(ticket["criteria"]) & set(found.waiting):
                    ticket.pop("stopped", None)
                    ticket.update(tries=0, begun=[])
    outcome = "failed" if wrong else "passed"
    log.add(common_dir, feature, "approve spec", outcome, shown, parts=found.waiting)
    if not wrong:
        _commit(found.path, feature, ", ".join(name for name in found.waiting if "." in name))
        shown += "\n\nNext: `/buildmax:build` builds it, until its preview opens."
    return shown


def _commit(path, feature, names):
    """Commit the spec alone, so that nobody has to ask for that."""
    folder, file = path[: -len(f"/{spec.SPECS}/{feature}.md")], f"{spec.SPECS}/{feature}.md"
    head, why = f"📝 docs(spec): approve {feature}", "The user approved what this feature will do."
    technical = f"Technical:\n- {file} — approve {names or 'the text'}\n\nSpec: {file}"
    branches.ask_git(folder, "add", "--", file)
    if branches.ask_git(folder, "diff", "--cached", "--name-only", "--", file).stdout:
        branches.commit_all(folder, "-m", head, "-m", why, "-m", technical, "--", file)


def main(name):
    common_dir, branch = spec.place(os.getcwd())
    print(approve(common_dir, state.find(common_dir, branch, name.strip())))


if __name__ == "__main__":
    crash.run(main, *sys.argv[1:])
