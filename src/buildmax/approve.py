"""Records that the user approves the spec. Only the /buildmax:approve skill runs this file.

It always ends with success, because Claude Code would show a failed command as its own error.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import log, spec, state


def approve(common_dir, feature):
    """Approve what is new or changed in the spec, and return what to tell the user."""
    found = spec.check(common_dir, feature)
    wrong = found.problems + [f"Not answered yet: {question}" for question in found.blocking]
    if not wrong and not found.waiting:
        return "Nothing to approve: you have approved this spec, and it did not change since."
    if wrong:
        shown = "\n- ".join(["Not approved, because the spec is not finished:", *wrong])
    else:
        shown = f"Approved the spec of {feature}:\n{spec.summary(found.parts, found.waiting)}"
        with state.change(common_dir, feature) as current:
            current["approved"] = found.parts
    outcome = "failed" if wrong else "passed"
    log.add(common_dir, feature, "approve spec", outcome, shown, parts=found.waiting)
    return shown


def main(name):
    try:
        common_dir, branch = spec.place(os.getcwd())
        print(approve(common_dir, state.find(common_dir, branch, name.strip())))
    except state.StateError as reason:
        print(reason)


if __name__ == "__main__":
    main(*sys.argv[1:])
