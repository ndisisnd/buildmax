"""Sets up a repo for buildmax and kermit. The /buildmax:setup skill runs this file.

It always ends with success, because Claude Code would show a failed command as its own error.
"""

import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import log, prek, tools

START, END = "<!-- buildmax -->", "<!-- /buildmax -->"
CHANGELOG = "# Changelog\n\nAll notable changes to this project will be documented here.\n"
BLOCK = f"""{START}
## Commits and buildmax

Every git commit in this repo follows the kermit style. Use the `buildmax:kermit` skill before you write a commit message.

Exception, which wins over the kermit skill and any other commit rule in this file: while a buildmax feature is open, commits on its branch and on its ticket branches use kermit's message format but do not touch `CHANGELOG.md`, because buildmax writes one entry for the whole feature just before the pull request to main. Open features and their ticket branches are listed in `buildmax/state.json` in the folder that `git rev-parse --git-common-dir` prints. All other commits follow kermit in full.
{END}"""


class RefusedError(Exception):
    """Setup cannot go ahead. The message is meant for the user."""


def set_up(folder):
    """Set up the repo that contains `folder`, and return what was done."""
    found = _git(folder, "rev-parse", "--show-toplevel", "--git-common-dir")
    if found.returncode:
        raise RefusedError(
            "this folder is not inside a git repository. "
            "Run `git init`, or start Claude Code in your project."
        )
    root, common_dir = found.stdout.splitlines()
    common_dir = os.path.realpath(os.path.join(folder, common_dir))  # It may be relative.
    writes, done = _plan(root)
    for path, text in writes.items():
        with open(path, "w", encoding="utf-8", newline="") as file:
            file.write(text)
    added, not_done = tools.add_tools(root)
    try:
        added += prek.add_checks(root, common_dir)
    except tools.NotDoneError as reason:
        not_done.append(str(reason))
    done += added + [f"Not done: {reason}" for reason in not_done]
    branch = _git(folder, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip() or "HEAD"
    outcome = "failed" if not_done else "passed"
    log.add(common_dir, branch, "setup", outcome, "; ".join(done) or "nothing to change")
    return done


def _plan(root):
    """Return the new text of each file that needs one, and what that does. Writes nothing."""
    writes, done = {}, []
    changelog = os.path.join(root, "CHANGELOG.md")
    if not os.path.lexists(changelog):
        writes[changelog] = CHANGELOG
        done.append("Created CHANGELOG.md")
    for name in ("CLAUDE.md", "AGENTS.md"):
        path = os.path.join(root, name)
        exists = os.path.exists(path)
        if not exists and name == "AGENTS.md":
            continue
        try:
            old = ""
            if exists:
                with open(path, encoding="utf-8", newline="") as file:
                    old = file.read()
        except (OSError, ValueError) as error:
            raise RefusedError(f"{name} cannot be read: {error}") from error
        new, verb = _with_block(old, name)
        if new != old:
            writes[path] = new
            done.append(f"{verb} {name}")
    for path in writes:
        if not os.access(path if os.path.exists(path) else root, os.W_OK):
            raise RefusedError(f"{os.path.basename(path)} cannot be written.")
    return writes, done


def _with_block(old, name):
    """Return the text with the current block in it, and the words for what that did."""
    newline = "\r\n" if "\r\n" in old else "\n"
    block = BLOCK.replace("\n", newline)
    # A marker counts only on a line of its own, not where the text merely mentions it.
    marks = list(re.finditer(rf"^({START}|{END})(?=\r?$)", old, re.MULTILINE))
    if not marks:
        gap = ""
        if old:
            gap = newline if old.endswith("\n") else newline * 2
        return old + gap + block + newline, "Added the commit rule to"
    if [mark[0] for mark in marks] != [START, END]:
        raise RefusedError(
            f"the buildmax markers in {name} are broken. It needs one `{START}` line, "
            f"then one `{END}` line. Repair or delete them, and run setup again."
        )
    return old[: marks[0].start()] + block + old[marks[1].end() :], "Updated the commit rule in"


def _git(folder, *args):
    return subprocess.run(["git", "-C", folder, *args], check=False, capture_output=True, text=True)


def main():
    try:
        done = set_up(os.getcwd())
    except RefusedError as reason:
        print(f"buildmax setup stopped, and nothing was changed: {reason}")
        return
    if done:
        print("buildmax setup:")
        for line in done:
            print(f"- {line}")
    else:
        print("buildmax and kermit are already set up here. Nothing changed.")


if __name__ == "__main__":
    main()
