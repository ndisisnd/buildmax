"""Answers a question of Claude Code for the user, where buildmax itself needs the permission:

- reading the bundled kermit skill, which lies outside the user's project;
- buildmax's own scripts for a build, but not the ones that only the user starts;
- opening the spec step, which approves nothing;
- recording in the main thread that the user approved a spec, with no more than a feature's name;
- the timer that shows the progress, in the Monitor tool of the main thread;
- for a helper: to read and edit in the folder of a ticket that is being built.

Claude Code runs this PermissionRequest hook (see hooks/hooks.json) only when it is about to ask.
Printing nothing, or failing, leaves the question to be asked.
"""

import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

from buildmax import branches, state

# Which agent runs each script. The build belongs to the main thread.
RUNS = {"build": None, "small": None, "helper": "buildmax:helper", "review": "buildmax:reviewer"}
KERMIT = os.path.join(ROOT, "skills", "kermit")
# One command, with plain words after it, and text on stdin in which the shell changes nothing. A
# helper that starts also gets paths, in single quotes when the shell would change them.
SCRIPT = re.compile(
    rf'python3 -I -S "{re.escape(ROOT)}/src/buildmax/(build|small|helper|review)\.py"'
    r"(?:[ \w.,-]*|(?<=helper\.py\") (?:brief|code)(?: +(?:[\w.,/-]+|'[^'\n]*',?))*)"
    r"( <<'EOF'\n(?:(?!EOF\n).*\n)*EOF)?\s*"
)
NAME = r"[a-z0-9]+(?:-[a-z0-9]+)*"  # Of a feature.
# One line with the name of a feature. Nothing may follow it, not even a space.
TIMER = re.compile(rf'python3 -I -S "{re.escape(ROOT)}/src/buildmax/progress\.py" {NAME}')


def is_allowed(call):
    tool, given = call["tool_name"], call["tool_input"]
    agent = call.get("agent_type") if call.get("agent_id") else None
    if tool == "Skill":
        if given["skill"] == "buildmax:approve":  # Its argument becomes a part of a shell command.
            plain = re.fullmatch(f"(?:{NAME})?", given.get("args", ""))
            return bool(plain) and not call.get("agent_id")
        return given["skill"] == "buildmax:spec" and not agent
    if tool == "Bash":
        found = SCRIPT.fullmatch(given["command"])
        return bool(found) and agent == RUNS[found[1]]
    if tool == "Monitor":  # Any other input, such as `ws`, could open something else.
        known = given.keys() <= {"command", "description", "timeout_ms"}
        return known and not call.get("agent_id") and bool(TIMER.fullmatch(given["command"]))
    path = os.path.join(call["cwd"], given.get("file_path") or given["notebook_path"])
    # A ".." after a symlink means one file to the system and another if dropped as text first.
    paths = {os.path.realpath(path), os.path.realpath(os.path.normpath(path))}
    if tool == "Read" and all(_inside(path, KERMIT) for path in paths):
        return True
    return agent == RUNS["helper"] and all(map(_in_a_ticket, paths))


def _in_a_ticket(path):
    for common_dir in state.common_dirs(path):
        for current in state.load(common_dir).values():
            for ticket in current["tickets"].values():
                if ticket["status"] == "building" and not ticket.get("stopped"):
                    folder = os.path.realpath(branches.ticket_folder(common_dir, ticket["branch"]))
                    # No hidden files: they hold secrets and settings, such as .env and .git.
                    if _inside(path, folder) and "/." not in path[len(folder) :]:
                        return True
    return False


def _inside(path, folder):
    return path.startswith(folder + os.sep) or path == folder


if __name__ == "__main__" and is_allowed(json.load(sys.stdin)):
    decision = {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}
    print(json.dumps({"hookSpecificOutput": decision}))
