"""The branches and folders of a feature and its tickets, and the main branch they came from."""

import json
import os
import subprocess
import time
from threading import Lock

from buildmax import results, spec, state
from buildmax.scans import TEST_FILE, call, git
from buildmax.state import StateError, change

ADDING = Lock()  # Git cannot list its worktrees while it adds one.
# How to install exactly what a lock file says, from the shared cache where possible.
INSTALLS = {
    "package-lock.json": "npm ci --prefer-offline --no-audit --no-fund --loglevel=error",
    "pnpm-lock.yaml": "pnpm install --frozen-lockfile --prefer-offline",
    "yarn.lock": "yarn install --frozen-lockfile",
    "bun.lock": "bun install --frozen-lockfile",
    "uv.lock": "uv sync --locked",
}
# For git: not the documents, nor what only the checks before the pull request read.
NOT_APP = (
    *(":!docs", ":!*README.md", ":!*CHANGELOG.md", ":!*playwright.config.*"),
    *(":!.gitleaksignore", ":!osv-scanner.toml"),
)


def start_ticket(common_dir, feature, ticket_id):
    """Return the folder of a ticket, which has its branch and packages. Safe to run again."""
    branch = state.load(common_dir)[feature]["tickets"][ticket_id].get("branch")
    folder = branch and ticket_folder(common_dir, branch)
    if folder and os.path.isdir(folder):
        return folder
    where = (common_dir, feature, ticket_id)
    return logged(*where, "start ticket", _start, *where, branch)


def remove_folders(common_dir, feature):
    """Remove the folder of each merged ticket. Its branch stays, and so does work in the folder."""
    for ticket in state.load(common_dir)[feature]["tickets"].values():
        branch = ticket.get("branch")
        if ticket["status"] == "done" and branch and branch != feature:
            folder = ticket_folder(common_dir, branch)
            if os.path.isdir(folder):
                ask_git(
                    common_dir, "worktree", "remove", folder
                )  # Git refuses when it is not clean.


def ticket_folder(common_dir, branch):
    """Return the folder of a ticket, or of the feature when that is its branch."""
    known = spec.worktrees(common_dir).get(branch)
    if known:
        return known[0][len("worktree ") :]
    return own_folder(common_dir, branch)


def own_folder(common_dir, branch):
    """Return a place beside the project, where its git, linters and tests do not look."""
    return os.path.join(f"{os.path.dirname(common_dir)}-tickets", branch)


def _start(common_dir, feature, ticket_id, recorded):
    branch = recorded
    if not recorded:
        # A branch or folder with this name can hold work, such as that of a cancelled build.
        branch, number = f"{feature}-{ticket_id}", 1
        with ADDING:
            while not _is_free(common_dir, feature, branch):
                number += 1
                branch = f"{feature}-{ticket_id}-{number}"
    with ADDING:
        folder = ticket_folder(common_dir, branch)
        _add_folder(common_dir, feature, branch, folder, recorded)
    for part in installs(folder):
        logged(common_dir, feature, ticket_id, "install packages", install, *part)
    # Recorded last, so that a start that failed or was interrupted begins again.
    if not recorded:
        with change(common_dir, feature) as current:
            base = ask_git(common_dir, "rev-parse", ref(branch)).stdout.strip()
            current["tickets"][ticket_id].update(
                status="building", branch=branch, base=base, started=time.time()
            )
    return folder


def _is_free(common_dir, feature, branch):
    """Return whether nothing is on this branch or in its folder, except an interrupted start."""
    if ask_git(common_dir, "rev-list", f"{ref(feature)}..{ref(branch)}").stdout:
        return False
    known = spec.worktrees(common_dir).get(branch, [])
    folder = own_folder(common_dir, branch)
    if not os.path.exists(folder):
        return not known or known[0] == f"worktree {folder}"
    clean = known[:1] == [f"worktree {folder}"] and "locked initializing" not in known
    return clean and not git(folder, "status", "--porcelain").stdout


def _add_folder(common_dir, feature, branch, folder, recorded):
    """Make the worktree, or go on with the one that an interrupted start left."""
    known = spec.worktrees(common_dir).get(branch, [""])
    if known[0] == f"worktree {folder}" and not os.path.exists(folder):
        ask_git(common_dir, "worktree", "remove", folder)  # Git forgets the folder that is gone.
        known = [""]
    if known[0] == f"worktree {folder}":
        made = ask_git(folder, "merge", "-q", "--ff-only", ref(feature))
    elif recorded:
        made = ask_git(common_dir, "worktree", "add", "-q", folder, branch)
    else:  # -B also takes a branch that is there, which has no commits of its own.
        made = ask_git(common_dir, "worktree", "add", "-q", "-B", branch, folder, ref(feature))
    if made.returncode:
        raise StateError(f"The folder {folder} could not be made. Git says: {made.stderr.strip()}")


def installs(folder):
    """Return the folder, lock file and command of each install that a ticket's folder needs."""
    try:
        with open(os.path.join(folder, ".cook", "stack.lock.json"), encoding="utf-8") as file:
            roots = [part["root"] for part in json.load(file)["parts"]]
    except FileNotFoundError:
        roots = ["."]
    found = {}
    for root in roots:
        # A part without a lock file of its own shares the one at the top.
        places = [
            (os.path.normpath(os.path.join(folder, base)), lock)
            for base in (root, ".")
            for lock in INSTALLS
        ]
        place = next((place for place in places if os.path.exists(os.path.join(*place))), None)
        if place:
            found[place] = (*place, INSTALLS[place[1]])
    return found.values()


def install(folder, lock, command):
    try:
        result = call(command.split(), folder)
        failed, output = result.returncode, result.stdout
    except OSError as error:
        failed, output = True, str(error)
    if failed:
        says = "\n".join(output.strip().splitlines()[:5])
        raise StateError(
            f"The packages could not be installed in {folder}. `{command}` says:\n{says}\n"
            f"Check the internet connection, and that {lock} is up to date. Then try again."
        )
    return command


def install_changed(folder, before):
    """Install the packages anew where a lock file changed since this commit, committed or not."""
    changed = ask_git(folder, "diff", "--name-only", before).stdout.splitlines()
    for place, lock, command in installs(folder):
        if os.path.relpath(os.path.join(place, lock), os.path.realpath(folder)) in changed:
            install(place, lock, command)


def logged(common_dir, feature, ticket_id, action, run, *args):
    """Run a step of a ticket, log it with its duration, and return what it returned."""
    row = results.run_check(
        common_dir,
        feature,
        action,
        lambda: ("passed", run(*args)),
        worktree=None,
        files=[],
        settings=None,
        tool_version=None,
        ticket=ticket_id,
        reusable=False,
    )
    return row["detail"]


def is_ancestor(folder, commit, other):
    found = ask_git(folder, "merge-base", "--is-ancestor", commit, other)
    if found.returncode > 1:
        raise StateError(f"Git could not compare {commit} and {other}: {found.stderr.strip()}")
    return found.returncode == 0


def head_of(folder, place="HEAD"):
    """Return the commit there, empty when there is none."""
    return ask_git(folder, "rev-parse", "-q", "--verify", place).stdout.strip()


def commit_all(folder, *how):
    """Commit what is staged, for buildmax itself."""
    made = call(["git", "commit", "-q", *how], folder)
    if made.returncode:
        raise StateError(
            f"The commit checks stopped a commit of buildmax itself:\n{made.stdout[-3000:].strip()}\n"
            "When these checks are older than buildmax, `/buildmax:setup` brings the newest."
        )


def forward(common_dir, branch, other):
    """Move a branch ahead to another one that has all its work. Return what git says.

    Git itself refuses this when it would lose a commit, or files that the user has not committed.
    """
    place = spec.worktrees(common_dir).get(branch)
    if place:
        return ask_git(place[0][len("worktree ") :], "merge", "-q", "--ff-only", other)
    return ask_git(common_dir, "fetch", "-q", ".", f"{other}:{ref(branch)}")


def branch_exists(common_dir, branch):
    return not ask_git(common_dir, "rev-parse", "--verify", ref(branch)).returncode


def ref(branch):
    return f"refs/heads/{branch}"


def ask_git(folder, *args):
    return subprocess.run(["git", "-C", folder, *args], check=False, capture_output=True, text=True)


def main_branches(folder, current):
    """Return the name of the main branch, and each place where it is, the one of the remote first."""
    shown = ask_git(
        folder, "for-each-ref", "--format=%(refname) %(symref)", *("refs/heads", "refs/remotes")
    )
    refs = dict(line.split(" ") for line in shown.stdout.splitlines())
    remotes = [name.split("/")[2] for name in refs if name.startswith("refs/remotes/")]
    remote = f"refs/remotes/{'origin' if 'origin' in remotes else next(iter(remotes), '')}/"
    head = refs.get(f"{remote}HEAD", "")[len(remote) :]
    for name in filter(None, (head, "main", "master", current.get("main"))):
        places = [place for place in (f"{remote}{name}", ref(name)) if place in refs]
        if places:
            return name, places
    return None, []


def base_of(folder, feature, current, commit="HEAD"):
    """Return the commit where the feature left the main branch, also after it took in more."""
    places = main_branches(folder, current)[1]
    if places:
        return ask_git(folder, "merge-base", commit, *places).stdout.strip()
    # The main branch is not known. Before the build, the feature's only commit is its spec.
    file = os.path.join(spec.SPECS, f"{feature}.md")
    return ask_git(folder, "log", "--diff-filter=A", "--format=%H^", "--", file).stdout.split()[-1]


def changed_code(common_dir, current, commit, other):
    """Return the files of the app that the feature itself changed between two commits.

    Left out are documents, tests, and what came from the main branch and git merged by itself.
    """

    def differ(before, after):
        found = ask_git(common_dir, "diff", "--name-only", before, after, "--", *NOT_APP)
        if found.returncode:  # A commit is gone, so nothing is known about it.
            return {"all files"}
        return {name for name in found.stdout.splitlines() if not TEST_FILE.search(name)}

    own_steps = current.get("numbered", ())  # buildmax itself gave the app its next version number.
    found = differ(commit, other)
    steps = ask_git(common_dir, "rev-list", "--first-parent", "--parents", f"{commit}..{other}")
    steps = [line.split() for line in steps.stdout.splitlines()]
    if not found or not any(len(step) > 2 or step[0] in own_steps for step in steps):
        return sorted(found)
    if head_of(common_dir, commit) != steps[-1][1]:
        return sorted(found)  # The history was written anew.
    own, places = set(), main_branches(common_dir, current)[1]
    for step, before, *merged in steps:
        if step in own_steps:
            continue
        if merged and any(is_ancestor(common_dir, merged[0], place) for place in places):
            # What git makes of this merge by itself. Only the rest is somebody's work.
            made = ask_git(common_dir, "merge-tree", "--write-tree", before, merged[0])
            own |= differ(made.stdout.split("\n")[0], step)
        else:
            own |= differ(before, step)
    return sorted(own & found)
