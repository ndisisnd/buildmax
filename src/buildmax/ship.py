"""What comes after the user accepted the preview: the newest main branch, the last checks, the
changelog entry and the pull request. A problem goes back to the build, or waits for the user. What
comes after that is in release.py."""

import os
import re
import subprocess
import tempfile
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor

from buildmax import (
    build,
    changelog,
    checks,
    criteria,
    hosts,
    journeys,
    log,
    migrations,
    progress,
    release,
    run_tests,
    scans,
    spec,
    state,
)
from buildmax.branches import (
    ask_git,
    commit_all,
    head_of,
    install_changed,
    is_ancestor,
    main_branches,
)
from buildmax.state import StateError, change

REPAIRS = 2  # For each kind of check. After that, the user decides.
TIMEOUT = 120  # Seconds for the remote.

# what: in short, by which the problem is known again. more: for the one who repairs it. how: what
# the user can do, instead of the usual choices.
Problem = namedtuple(
    "Problem", "kind what more criteria repair keys how", defaults=("", (), True, {}, "")
)


# main: the commit of the main branch. name: what that branch is called.
class Place(namedtuple("Place", "common_dir feature folder current name main")):
    """The feature that is shipped. name and main: of the main branch."""

    __slots__ = ()

    @property
    def branch(self):
        return state.branch_of(self.feature, self.current)


def go_on(common_dir, feature, folder):
    """Do all that can be done now, and return what comes next. Safe to run again at any time."""
    current = state.load(common_dir)[feature]
    progress.work(common_dir, feature, "checks", "buildmax takes in the newest main branch")
    remote, name, main = newest_main(folder, current)
    here = Place(common_dir, feature, folder, current, name, main)
    if is_ancestor(folder, "HEAD", here.main):  # Merged by hand, or before an interruption.
        return release.begin(here)
    clash = _take_in(here)
    if clash:
        return stop(here, [clash])
    if not ask_git(folder, "diff", "--name-only", here.main, "HEAD").stdout:
        return release.begin(here)
    release.number(here)
    entry = current.get("entry")
    if entry and build.changed_code(common_dir, current, entry["commit"], head_of(folder)):
        entry = None
    if entry:  # Before the checks, so that they see all that is sent.
        changelog.write(here, entry["text"])
        runs = ("merge", "the last checks run again, now with the changelog entry")
    else:
        runs = ("checks", "the last checks run")
    progress.work(common_dir, feature, *runs)
    problems, lines = _check(here)
    if problems:
        return stop(here, problems)
    if not entry:
        return changelog.ask(here)
    let = list(_exceptions(here))
    url = _open_pull(here, remote, entry["text"], lines, let) if remote else ""
    lines += [f"Let pass by the user: {line}" for line in let]
    return release.start(here, remote, url, lines)


def newest_main(folder, current):
    """Fetch, and return the remote, and the name and commit of the main branch."""
    remotes = ask_git(folder, "remote").stdout.split()
    remote = "origin" if "origin" in remotes else next(iter(remotes), None)
    if remote:
        ask_remote(folder, "fetch", "-q", remote)
    name, places = main_branches(folder, current)
    if not places:
        raise StateError("Which branch is the main one? There is no `main` or `master`.")
    return remote, name, head_of(folder, places[0])


def ask_remote(folder, *command):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        done = scans.call(["git", *command], folder, env, timeout=TIMEOUT)
        failed, says = done.returncode, done.stdout.strip()
    except subprocess.TimeoutExpired:
        failed, says = True, "nothing, for too long."
    if failed:
        raise StateError(
            f"`git {' '.join(command)}` did not work. Check the internet connection and your login "
            f"there, then type `/buildmax:build`. Git says: {says}"
        )


def _take_in(here):
    """Merge the newest main branch into the feature. Return the problem when git cannot."""
    folder, before = here.folder, head_of(here.folder)
    if not head_of(folder, "MERGE_HEAD"):
        changelog.undo_half(here)
        build.refuse_uncommitted(folder)
        if is_ancestor(folder, here.main, "HEAD"):
            return None
        text = f"🔧 chore: take in the newest {here.name}"
        made = ask_git(folder, "merge", "-q", "--no-ff", "-m", text, here.main)
        if made.returncode and not head_of(folder, "MERGE_HEAD"):
            raise StateError(f"{here.name} could not be merged. Git says: {made.stderr.strip()}")
    clash = ask_git(folder, "diff", "--name-only", "--diff-filter=U").stdout.splitlines()
    if "CHANGELOG.md" in clash:  # The entry of this feature is written on top of it again.
        ask_git(folder, "checkout", "-q", "MERGE_HEAD", "--", "CHANGELOG.md")
        clash.remove("CHANGELOG.md")
    if clash:
        return Problem(
            "MRG",
            f"The newest {here.name} changed the same lines in {', '.join(clash)}.",
            "Resolve the marked places in these files, so that both sides keep what they need.",
        )
    if head_of(folder, "MERGE_HEAD"):
        commit_all(folder, "--no-edit", "--cleanup=strip")
    install_changed(folder, before)
    log.add(here.common_dir, here.feature, "take in main", "passed", here.main)
    return None


# The checks


def _check(here):
    """Run the checks side by side. Return the problems that the user did not let pass, and lines."""

    def run(lane):
        kind, check = lane
        try:
            return check(here, checks.Commit(here.folder))
        except (scans.NotRunError, StateError) as reason:
            return [Problem(kind, str(reason), repair=False)], ""

    lanes = (
        *(("INT", _tests), ("JRN", _journeys), ("SEC", _secrets), ("PKG", _packages)),
        ("MIG", migrations.check),
    )
    with ThreadPoolExecutor() as pool:
        ran = list(pool.map(run, lanes))
    passes = {found.get("what") for _, found in let_pass(here)}
    problems = [each for found, _ in ran for each in found if each.what not in passes]
    return problems, [line for _, line in ran if line]


def _tests(here, _):
    """The acceptance tests, then the full suite, on top of the newest main."""
    where = (here.common_dir, here.feature)
    wrong = criteria.check(*where, here.folder, here.current)
    if wrong:
        return [Problem("ACC", text, criteria=names) for _, text, names in wrong], ""
    before = len(log.rows(*where))
    passed, shown = run_tests.run_tests(here.folder)
    if passed:
        shown = "they passed." if "passed before" in shown else shown  # Reused.
        return [], f"All tests, on the newest {here.name}: {shown}"
    rows = [row for row in log.rows(*where)[before:] if row["action"].startswith("tests")]
    names = "; ".join(filter(None, (row["detail"] for row in rows))) or "the run did not end well"
    what = f"Tests fail together with the newest {here.name}: {names}."
    return [Problem("INT", what, run_tests.short(shown))], ""


def _journeys(here, commit):
    wrong, shown = journeys.check(commit, here.feature)
    return ([Problem("JRN", wrong, shown)], "") if wrong else ([], f"Critical journeys: {shown}")


def _secrets(here, commit):
    """Look at every commit since the main branch, because a secret stays in the history."""
    head, found = head_of(here.folder), []
    where = f"--log-opts=--remerge-diff {here.main}..{head}"

    def run():
        found.extend(scans.secrets(here.folder, where))
        places = [f"{rule} in {file}, line {line}" for _, rule, file, line, _ in found]
        return "failed" if found else "passed", "; ".join(places)

    commit.run(
        "secrets of the branch",
        run,
        files=[".gitleaksignore", ".gitleaks.toml"],
        settings=[scans.SECRETS, where],
        tool_version=checks.version_of("gitleaks"),
    )
    problems = []
    for made, rule, file, line, fingerprint in found:
        old, new = (
            scans.git(here.folder, "show", f"{at}:{file}").stdout.splitlines()
            for at in (made, "HEAD")
        )
        there = any(text in new for text in old[line - 1 : line])
        what = f"A secret ({rule}) is in {file}, line {line}, of the commit {made[:8]}."
        more = "The file no longer has it, but the history has."
        if there:
            more = "The file still has it. It belongs in a setting that git ignores."
        keys = {"fingerprint": fingerprint, "there": there}
        problems.append(Problem("SEC", what, more, repair=False, keys=keys))
    findings = here.current["review"]["findings"].values()
    real = {each.get("what") for each in findings if "fix" in each}  # The user said so.
    if problems and all(each.what in real and not each.keys["there"] for each in problems):
        _join_commits(here, head)
        return _secrets(here, commit)
    return problems, "Secrets: none, in any commit"


def _join_commits(here, head):
    """Make one commit of the whole branch, so that no older one holds the secret."""
    words = ask_git(
        here.folder, "log", "--reverse", "--no-merges", "--format=%B", f"{here.main}..{head}"
    )
    text = f"✨ feat: build {here.feature}\n\nOne commit, because an older one held a secret.\n\n"
    made = ask_git(
        here.folder, "commit-tree", f"{head}^{{tree}}", "-p", here.main, "-m", text + words.stdout
    )
    ask_git(here.folder, "reset", "-q", "--soft", made.stdout.strip())
    shown = f"{head} became {made.stdout.strip()}"
    log.add(here.common_dir, here.feature, "join commits", "passed", shown)


def _packages(here, commit):
    names = ask_git(here.folder, "ls-files").stdout.splitlines()
    locks = [name for name in names if os.path.basename(name) in scans.LOCK_FILES]
    if not locks:
        return [], ""
    serious, others, old = checks.package_problems(commit, locks, here.main)
    line = f"Packages: this feature brings {len(serious) or 'no'} serious security problem"
    line += "s" if len(serious) > 1 else ""
    if others:
        line += f". Warnings: {'; '.join(others)}"
    if old:
        line += f". {here.name} had these before, and they need work of their own: {'; '.join(old)}"
        log.add(here.common_dir, here.feature, "problem of main", "warning", "; ".join(old))
    more = "Take a version without the problem, or another package."
    return [Problem("PKG", each, more) for each in serious], line


# The problems


def stop(here, problems):
    """Send what a helper can repair to the build, and ask the user about the rest."""
    asked, ids = [], []
    with change(here.common_dir, here.feature) as current:
        findings = current["review"]["findings"]
        for each in problems:
            own = {id: found for id, found in findings.items() if id.startswith(each.kind)}
            same = [id for id in own if "waits" in own[id] and own[id]["what"] == each.what]
            tried = sum("fix" in found for found in own.values())
            number = 1 + max((int(re.split(r"\D+", id)[1]) for id in own), default=0)
            text = " ".join(f"{each.what} {each.more}".split())
            found = {"text": f"Critical | {text} | none", "what": each.what, **each.keys}
            found["criteria"] = list(each.criteria)
            fix = each.repair and tried < REPAIRS
            found["fix" if fix else "waits"] = True
            id = same[0] if same else f"{each.kind}-{number}.1"
            findings[id] = found
            how = each.how.format(id=id) or _choices(id, each)
            asked += [] if fix else [f"- {id}: {text}\n  {how}"]
            ids += [] if fix else [id]
    for text in asked:
        log.add(here.common_dir, here.feature, "ask the user", "failed", text)
    lines = [f"{here.feature} waits for the user. Tell them in plain English:", *asked]
    if len(asked) == len(problems):
        block = progress.wait(
            here.common_dir, here.feature, f"your decision about {', '.join(ids)}"
        )
        return build.under(block, [*lines, "Then stop."])
    return "\n".join([*(lines if asked else ()), build.next_steps(here.common_dir, here.feature)])


def _choices(id, problem):
    if problem.keys:
        return (
            f"When it is no real secret: `/buildmax:cancel {id} false alarm: <why>`. When it is real: "
            f"make it invalid where it came from. Then `/buildmax:retry {id}` takes it out of the "
            "files and the history. Nothing lets a real secret pass."
        )
    if problem.kind == "SEC":
        return "Repair that, then type `/buildmax:build`."
    if problem.repair:
        first = f"`/buildmax:retry {id} <hint>` has it repaired"
    else:
        first = "Repair that and type `/buildmax:build`"
    return f"{first}, or `/buildmax:cancel {id} <reason>` lets this code pass as it is."


def allow_secret(common_dir, feature, id, reason):
    """Put one false alarm in the list of Gitleaks. Only the user can ask for this."""
    finding = state.load(common_dir)[feature]["review"]["findings"][id]
    if "fingerprint" not in finding or not re.match(r"false alarm\W+\w", reason, re.IGNORECASE):
        raise StateError(
            "A leaked secret can never pass. Only when it is no real secret, type "
            f"`/buildmax:cancel {id} false alarm: <why>`"
        )
    folder = spec.folder_of(common_dir, feature)
    build.refuse_uncommitted(folder)
    old = scans.read(folder, ".gitleaksignore").rstrip("\n")
    with open(os.path.join(folder, ".gitleaksignore"), "w", encoding="utf-8") as file:
        file.write(f"{old}\n# {' '.join(reason.split())}\n{finding['fingerprint']}\n".lstrip())
    ask_git(folder, "add", ".gitleaksignore")
    commit_all(
        folder, "-m", "🔧 chore(secrets): allow a false alarm", "-m", "The user confirmed it."
    )


def let_pass(here):
    """Yield each finding that the user accepted, for the code as it is now."""
    for id, found in here.current["review"]["findings"].items():
        if build.is_let_pass(here.common_dir, here.feature, here.current, found):
            yield id, found


# The pull request


def _open_pull(here, remote, text, lines, let):
    """Push the branch, and open its pull request or bring that up to date. Return its address.

    Return nothing when the remote is not at GitHub.
    """
    if not is_github(here.folder, remote):
        return ""
    known = ("list", "--head", here.branch, "--state", "open", "--json", "url", "--jq", ".[].url")
    try:
        url = github(here.folder, *known)
    except hosts.HostError as reason:
        log.add(here.common_dir, here.feature, "open pull request", "failed", str(reason))
        raise StateError(
            f"All checks are done, and {here.feature} is ready to merge into {here.name}. Nothing was "
            f"sent, because GitHub cannot be used: {reason} After that, type `/buildmax:build`."
        ) from None
    progress.work(here.common_dir, here.feature, "merge", "the pull request opens")
    ask_remote(here.folder, "push", "-q", remote, f"HEAD:refs/heads/{here.branch}")
    head, summary, bullets = changelog.parts(text)
    body = [summary, "## Acceptance", "\n".join(_acceptance(here))]
    body += ["## Checks", "\n".join(f"- {line}" for line in lines)]
    body += ["## Let pass by the user", "\n".join(f"- {line}" for line in let)] if let else []
    body += ["## Changes", bullets, changelog.spec_line(here)]
    with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8") as file:
        file.write("\n\n".join(body))
        file.flush()
        words = ("--title", head, "--body-file", file.name)
        try:
            if url:
                github(here.folder, "edit", url, *words)
            made = ("create", "--base", here.name, "--head", here.branch, *words)
            url = url or github(here.folder, *made)
        except hosts.HostError as reason:
            raise StateError(
                f"The branch is on GitHub without its pull request. {reason}"
            ) from None
    log.add(here.common_dir, here.feature, "open pull request", "passed", url)
    return url


def is_github(folder, remote):
    return "github" in ask_git(folder, "config", f"remote.{remote}.url").stdout


def github(folder, *args):
    command = ["gh", "pr", *args]
    return hosts.run(command, folder, None, "brew install gh", "gh auth login").strip()


def _acceptance(here):
    """Yield the result of each criterion, and what the user said."""
    accepted = {
        name: found["accepted"]
        for _, found in let_pass(here)
        for name in found.get("criteria", ())  # A finding of the review names none.
    }
    for name, part in here.current["approved"].items():
        if "." in name and not part.startswith("Retired |"):
            said = "not tested, because it is looks or wording" if part[-4:] == "none" else "passed"
            said = f"let pass by the user: {accepted[name]}" if name in accepted else said
            yield f"- {name}: {said}. {part.split(' | ', 1)[1].rpartition(' | ')[0]}"
    if "preview" in accepted:
        yield "- The user let the feature pass without a preview."
    else:
        steps = len(here.current["preview"]["steps"])
        yield f"- The user tried the preview, and passed each of its steps ({steps})."


def _exceptions(here):
    """Yield all that went past a check, with the user's reason."""
    for id, found in let_pass(here):
        what = found.get("what") or found["text"].split(" | ")[1]
        yield f"{what.rstrip('.')}. Reason: {found['accepted']} ({id})"
    for id, ticket in here.current["tickets"].items():
        for name, passed in ticket.get("passes", {}).items():
            yield f"The work of {id}, without the check of {name}. Reason: {passed['why']}"
    for name in {scans.EXCEPTIONS, ".gitleaksignore"} & {*changelog.changed(here)}:
        yield f"What the scans may pass over changed in this feature: see {name}."
