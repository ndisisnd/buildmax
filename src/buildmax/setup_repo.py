"""Sets up a repo for buildmax and kermit. The /buildmax:setup skill runs this file.

It always ends with success, because Claude Code would show a failed command as its own error.
"""

import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import crash, log, prek, tools
from buildmax.branches import ask_git

START, END = "<!-- buildmax -->", "<!-- /buildmax -->"
NEXT = """
Next: type this line as it is. It keeps in git only what setup added or changed.{} Then `/buildmax:spec <your idea>` starts a feature.
! {}git add {} && git commit -m '🔧 chore: set up buildmax' -- {}"""
CHANGELOG = "# Changelog\n\nAll notable changes to this project will be documented here.\n"
BLOCK = f"""{START}
## Commits and buildmax

Every git commit in this repo follows the kermit style. Use the `buildmax:kermit` skill before you write a commit message.

Exception, which wins over the kermit skill and any other commit rule in this file: while a buildmax feature is open, commits on its branch and on its ticket branches use kermit's message format but do not touch `CHANGELOG.md`, because buildmax writes one entry for the whole feature just before the pull request to main. Open features and their ticket branches are listed in `buildmax/state.json` in the folder that `git rev-parse --git-common-dir` prints. All other commits follow kermit in full.
{END}"""


ABOUT = """Buildmaxxing works with cook to help you cook better: linting, formatting, tests, security,
tooling and coding standards come from cook. buildmax gives you the plumbing and machinery."""
NEEDS_COOK = f"""buildmax setup needs one more thing: cook. Nothing was changed.

{ABOUT}

1. Get cook at https://github.com/ndisisnd/cook, or run this in your terminal:
   curl -fsSL https://raw.githubusercontent.com/ndisisnd/cook/main/install.sh | bash
2. Then type /buildmax:setup again."""
READY = f"""
You can start buildmaxxing.
{ABOUT}"""


class NoCookError(Exception):
    """cook is not installed, so setup has not started."""


class RefusedError(Exception):
    """Setup cannot go ahead. The message is meant for the user."""


def set_up(folder):
    """Set up the repo that contains `folder`.

    Return what was done, the line that commits it, and whether nothing was left undone.
    """
    found = ask_git(folder, "rev-parse", "--show-toplevel", "--git-common-dir")
    if found.returncode:
        raise RefusedError(
            "this folder is not inside a git repository. "
            "Run `git init`, or start Claude Code in your project."
        )
    if not os.path.isfile(tools.COOK):  # Without it, buildmax cannot test what it builds.
        raise NoCookError
    root, common_dir = found.stdout.splitlines()
    common_dir = os.path.realpath(os.path.join(folder, common_dir))  # It may be relative.
    writes, done = _plan(root)
    before, folders = _not_in_git(root), os.listdir(root)
    for path, text in writes.items():
        with open(path, "w", encoding="utf-8", newline="") as file:
            file.write(text)
    added, not_done = tools.add_tools(root)
    try:
        added += prek.add_checks(root, common_dir)
    except tools.NotDoneError as reason:
        not_done.append(str(reason))
    done += added + [f"Not done: {reason}" for reason in not_done]
    branch = ask_git(folder, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip() or "HEAD"
    outcome = "failed" if not_done else "passed"
    now = _not_in_git(root)
    own = {file for file in now if now[file] != before.get(file)}
    mixed = own & before.keys()
    for row in reversed(log.rows(common_dir, branch)):  # Runs that left something undone.
        if row["action"] != "setup" or row["outcome"] != "failed":
            break
        earlier = now.keys() & set(row.get("files", ()))
        own, mixed = own | earlier, mixed - earlier
    detail = "; ".join(done) or "nothing to change"
    log.add(common_dir, branch, "setup", outcome, detail, files=sorted(own))
    if not own or not_done:
        return done, "", not not_done
    also = f" It also holds changes of your own: {', '.join(sorted(mixed))}." if mixed else ""
    new = {file.partition("/")[0] for file in own} - set(folders)
    names = sorted(
        {file.partition("/")[0] if file.partition("/")[0] in new else file for file in own}
    )
    line = shlex.join(
        os.path.relpath(os.path.join(root, name), os.path.realpath(folder)) for name in names
    )
    # Critical journeys need it, and the user would hear that only after the preview.
    here = os.path.exists(os.path.join(root, "node_modules", ".bin", "playwright"))
    browser = "npx playwright install --only-shell chromium && " if here else ""
    return done, NEXT.format(also, browser, line, line), True


def _not_in_git(root):
    """Return when each file was last changed that git does not have as it is now."""
    places = ("--", ".", ":(exclude,glob)**/node_modules/**")
    shown = ask_git(root, "status", "--porcelain", "-z", "--no-renames", "-uall", *places).stdout
    found = {}
    for file in (line[3:] for line in shown.split("\0")[:-1]):
        path = os.path.join(root, file)
        found[file] = os.lstat(path).st_mtime_ns if os.path.lexists(path) else None
    return found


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


def main():
    try:
        done, line, ready = set_up(os.getcwd())
    except NoCookError:
        print(NEEDS_COOK)
        return
    except RefusedError as reason:
        print(f"buildmax setup stopped, and nothing was changed: {reason}")
        return
    if done:
        print("buildmax setup:")
        for each in done:
            print(f"- {each}")
        if ready:
            print(READY)
        if line:
            print(line)
    else:
        print("buildmax and kermit are already set up here. Nothing changed.")


if __name__ == "__main__":
    crash.run(main)
