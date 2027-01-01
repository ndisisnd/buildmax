"""What comes after the last checks: the merge, the live app or the tagged release, the smoke tests, and
the end of the feature. Running it again goes on where it stopped, and does nothing twice.

buildmax itself never runs a migration on a live database, and never moves or deletes a tag.
"""

import json
import os
import shutil
import time
from collections import namedtuple
from datetime import datetime, timezone

from buildmax import (
    build,
    checks,
    hosts,
    log,
    progress,
    scans,
    ship,
    show,
    smoke,
    spec,
    state,
    tags,
)
from buildmax.branches import (
    ask_git,
    forward,
    head_of,
    is_ancestor,
    logged,
    own_folder,
    ref,
    remove_folders,
)
from buildmax.state import StateError, change

WAIT = 240  # Seconds for GitHub's checks, and as many for a host that deploys by itself.
PAUSE = 5
END = """{feature} is shipped: it is merged into {main}, and closed in buildmax. {shown}

{lines}

It took {time} from {begin}{saved}.

Tell the user in plain English: what they have now and where, what was checked, each warning, what they let pass, and the time. Then stop."""
BACK = (
    "`/buildmax:restore` brings the version before back. That is only the app, not the database or the "
    "settings. Or `/buildmax:retry {id} <hint>` has this repaired and shipped, or `/buildmax:cancel {id} "
    "<reason>` lets it be as it is."
)
AGAIN = "`/buildmax:build` looks again, or `/buildmax:cancel {id} <reason>` lets it be as it is."

# What is shipped. part: of the project, as cook recorded it. online: the host and the file that shows
# it, or nothing.
Target = namedtuple("Target", "folder part online is_tool")


def _target(common_dir, feature):
    branch = state.branch_of(feature, state.load(common_dir)[feature])
    known = spec.worktrees(common_dir).get(branch)
    folder = known[0][len("worktree ") :] if known else os.path.dirname(common_dir)
    part = (checks.parts_of(folder) or [{"root": ".", "stack": None}])[0]
    online = next(iter(hosts.connected(common_dir, folder, part["root"])), None)
    package = json.loads(scans.read(os.path.join(folder, part["root"]), "package.json") or "{}")
    plugin = os.path.exists(os.path.join(folder, ".claude-plugin", "plugin.json"))
    is_tool = not online and (part["stack"] != "web" or bool(package.get("bin")) or plugin)
    return Target(folder, part, online, is_tool)


def number(here):
    """Give a tool its next version number, before the checks run."""
    target = _target(here.common_dir, here.feature)
    if target.is_tool:
        tags.write(here, target.part["root"])


# The merge


def start(here, remote, url, lines):
    """Merge what was just checked, and go on. `url` is the pull request, if there is one."""
    target = _target(here.common_dir, here.feature)
    try:  # Asked first, because after the merge it is too late to stop.
        before = target.online and target.online[0].look(target.online[1], here.name)
    except (hosts.HostError, OSError, ValueError, KeyError) as reason:
        why = reason if isinstance(reason, hosts.HostError) else "Its answer was not understood."
        raise StateError(
            f"Nothing was merged, because it is not known what is live now. {why} After that, type "
            "`/buildmax:build`."
        ) from None
    with change(here.common_dir, here.feature) as current:
        current["release"] = {"lines": lines, "before": before}
    problem = url and _wait_for_github(here, url)
    if problem:
        return ship.stop(here, [problem])
    if ship.newest_main(here.folder, here.current)[2] != here.main:
        return ship.go_on(here.common_dir, here.feature, here.folder)  # All is checked again.
    _save(here, merging=os.getpid())  # From here on, a cancel would come too late.
    progress.work(here.common_dir, here.feature, "merge", "the merge runs")
    if url:
        # A merge commit keeps the commits, so that git itself can tell later that this is merged.
        how = ("--merge", "--match-head-commit", head_of(here.folder))
        try:
            ship.github(here.folder, "merge", url, *how)
        except hosts.HostError as reason:
            said = reason.said.strip() or reason
            raise StateError(
                f"GitHub did not merge {url}, and buildmax does not go past its rules. When that is "
                f"settled, type `/buildmax:build`. GitHub says: {said}"
            ) from None
    elif remote:  # Git refuses this when the main branch moved, or is protected.
        ship.ask_remote(here.folder, "push", "-q", remote, f"HEAD:refs/heads/{here.name}")
    else:
        made = forward(here.common_dir, here.name, ref(here.branch))
        if made.returncode:
            raise StateError(
                f"{here.name} could not be moved to the new work, and nothing was lost. Commit or move "
                f"the files that git names, then type `/buildmax:build`. Git says: {made.stderr.strip()}"
            )
    main = ship.newest_main(here.folder, here.current)[2]
    if not is_ancestor(here.folder, "HEAD", main):
        raise StateError(
            f"GitHub has taken {url} and has not merged it yet, such as in a merge queue. When it is "
            "merged, type `/buildmax:build`."
        )
    return begin(here._replace(main=main))


def _wait_for_github(here, url):
    """Wait a short while for the checks at GitHub. Return the problem when one failed or still runs."""
    workflows = os.path.isdir(os.path.join(here.folder, ".github", "workflows"))
    progress.work(here.common_dir, here.feature, "merge", "buildmax waits for the checks at GitHub")
    begun, passes = time.monotonic(), {each.get("what") for _, each in ship.let_pass(here)}
    while True:
        try:
            found = json.loads(
                ship.github(here.folder, "checks", url, "--json", "name,bucket,link")
            )
        except hosts.HostError as reason:
            if "no checks reported" not in reason.said:
                raise StateError(f"GitHub did not say if its checks passed. {reason}") from None
            found = []
        for each in found:
            what = f"GitHub's check `{each['name']}` failed."
            if each["bucket"] in ("fail", "cancel") and what not in passes:
                return ship.Problem("CIR", what, f"See {each.get('link')}", repair=False)
        running = [each["name"] for each in found if each["bucket"] == "pending"]
        spent = time.monotonic() - begun
        # The first checks can take some seconds to show.
        if not running and (found or not workflows or spent > PAUSE * 4):
            return None
        if spent > WAIT:
            raise StateError(
                f"GitHub still runs: {', '.join(running)}. Nothing merges before that ends. Tell the "
                f"user to type `/buildmax:build` when it has: {url}"
            )
        time.sleep(PAUSE)


def begin(here):
    """Record that the main branch has the work, and go on."""
    with change(here.common_dir, here.feature) as current:
        current["step"] = "ship"
        current.setdefault("release", {"lines": []})["commit"] = here.main
        current["main"] = here.name
    log.add(here.common_dir, here.feature, "merge", "passed", f"{here.name} is {here.main}")
    return go_on(here.common_dir, here.feature)


# After the merge


def go_on(common_dir, feature):
    current = state.load(common_dir)[feature]
    target = _target(common_dir, feature)
    here = ship.Place(
        *(common_dir, feature, target.folder, current, current["main"]),
        current["release"]["commit"],
    )
    let = [
        f"{found['what']} Reason: {found['accepted']}"
        for id, found in ship.let_pass(here)
        if id[:3] == "LIV"
    ]
    if let:
        back = "The version before is live again, and this feature is not."
        return _close(here, back if "restored" in current["release"] else "", let)
    findings = current["review"]["findings"]
    if any(id[:3] == "LIV" and "fix" in findings[id] for id in build.to_build(current)):
        with change(common_dir, feature) as current:
            current["step"] = "build"
            if "restored" in current.pop("release"):  # It stays true when the repair is dropped.
                current["release"] = {"lines": [], "restored": True}
        return build.next_steps(common_dir, feature)
    how = AGAIN
    try:
        if target.online:
            before = (current["release"].get("before") or {}).get("live")
            how = BACK if before else AGAIN
            shown = _put_online(here, target)
        elif target.is_tool:
            tag, how = _next(here, target)
            shown = _tag(here, target, tag)
        else:
            shown = "The project is not connected to Vercel or Cloudflare, so nothing went online."
    except (hosts.HostError, scans.NotRunError, StateError) as reason:
        what = f"{here.name} has {feature} now, but there is a problem. {reason}"
        return ship.stop(here, [ship.Problem("LIV", what, "", (), False, {}, how)])
    return _close(here, shown)


def _save(here, **values):
    with change(here.common_dir, here.feature) as current:
        current["release"].update(values)


def _put_online(here, target):
    """Have the new version live, and try it. Return what to show."""
    progress.work(here.common_dir, here.feature, "live", "the new version goes online")
    address = logged(*here[:2], None, "deploy", _deploy, here, target)
    setting = ask_git(here.folder, "config", "buildmax.live").stdout.strip()
    address = setting or address
    if not address:
        raise StateError(
            "The new version is live, and its address is not known here, so it was not tried. Type "
            "`! git config buildmax.live https://<address>` once, then `/buildmax:build`."
        )

    folder = os.path.join(here.folder, target.part["root"])
    progress.work(here.common_dir, here.feature, "tried", "the smoke tests try the live app")
    shown = logged(*here[:2], None, "smoke tests", smoke.app, address, folder)
    return f"It is live at {target.online[0].name}: {address}. {shown}"


def _deploy(here, target):
    """Wait for the new version, or upload it when the host does not do that by itself."""
    host, link = target.online
    now, release = host.look(link, here.name), here.current["release"]
    before = release.get("before")
    # Right after the merge GitHub can still be without the mark that the version before has.
    alone = now["by_git"] or (before or {}).get("by_git") or hosts.by_workflow(here.folder)
    if not before:
        if alone:
            raise StateError(
                "It was merged before buildmax saw which version was live, so it cannot tell if the "
                f"new one is there. Look at {host.name}."
            )
        before = now
        _save(here, before=before)
    end = time.monotonic() + WAIT
    while alone and now["latest"] == before["latest"]:
        if time.monotonic() > end:
            raise StateError(
                f"{host.name} deploys by itself when {here.name} changes, and no new version came in "
                f"{WAIT // 60} minutes. Look there for the reason."
            )
        time.sleep(PAUSE)
        now = host.look(link, here.name)
    if now["latest"] == before["latest"]:
        copy = show.Copy(here.folder, here.main, target.part)
        try:
            _save(here, address=host.deploy(copy, link))
        finally:
            shutil.rmtree(copy.base)
        now = host.look(link, here.name)
    host.finish(link, now["latest"])
    if host.look(link, here.name)["live"] != now["latest"]:
        raise StateError(f"{host.name} has the new version, and people still see another one.")
    return now["address"] or state.load(here.common_dir)[here.feature]["release"].get("address")


def _next(here, target):
    """Return the tag of this release, and what the user can do when it does not work."""
    tag = here.current["release"].get("tag") or tags.following(here.folder, target.part["root"])
    _save(here, tag=tag)  # An interruption must not lead to another number.
    earlier = [each for each in tags.known(here.folder) if each != tag]
    return tag, (
        f"A release is never taken back{f': {earlier[-1]} is still there to install' if earlier else ''}. "
        "`/buildmax:retry {id} <hint>` has this repaired in a next release, or `/buildmax:cancel {id} "
        "<reason>` lets it be as it is."
    )


def _tag(here, target, tag):
    """Tag and publish the release, and try it. Return what to show."""
    folder, remote = here.folder, ship.newest_main(here.folder, here.current)[0]

    def publish():
        text = here.current.get("entry", {}).get("text", here.feature)
        tags.make(folder, tag, here.main, text)
        if remote:
            ship.ask_remote(folder, "push", "-q", remote, f"refs/tags/{tag}")
        return tags.publish(folder, tag, text) if ship.is_github(folder, remote) else ""

    shown = here.current["release"].get("shown")
    if shown is None:
        progress.work(here.common_dir, here.feature, "live", "the release gets its tag")
        shown = logged(*here[:2], None, "tag release", publish)
        _save(here, shown=shown)
    url = ask_git(folder, "remote", "get-url", remote).stdout.strip() if remote else here.common_dir
    progress.work(here.common_dir, here.feature, "tried", "the release is installed and started")
    logged(*here[:2], None, "smoke tests", smoke.tool, url, tag, target.part)
    return f"It is released as {tag}, which was installed and started. {shown}"


def restore(common_dir, feature):
    """Bring the version before back. Only the /buildmax:restore skill asks for this."""
    with build.alone(common_dir, feature, wait=False) as free:
        if not free and state.load(common_dir)[feature]["step"] == "ship":
            raise StateError(
                f"Nothing was brought back, because the new version of {feature} is still being put "
                "online. Type `/buildmax:restore` again when that has ended."
            )
        return _restore(common_dir, feature)


def _restore(common_dir, feature):
    current, target = state.load(common_dir)[feature], _target(common_dir, feature)
    before = ((current.get("release") or {}).get("before") or {}).get("live")
    if current["step"] != "ship" or not target.online or not before:
        raise StateError(f"There is no earlier live version of {feature} to bring back.")
    host, link = target.online
    try:
        host.restore(link, before)
        live = host.look(link, current["main"])["live"]
        reason = "" if live == before else "People still see another version."
    except hosts.HostError as error:
        reason = error
    if reason:
        log.add(common_dir, feature, "restore", "failed", str(reason))
        raise StateError(f"{host.name} did not bring it back. {reason}")
    with change(common_dir, feature) as current:
        current["release"]["restored"] = True
        for id, found in current["review"]["findings"].items():
            if id[:3] == "LIV" and found.pop("waits", None):
                found["fix"] = True
    log.add(common_dir, feature, "restore", "passed", before)
    return (
        f"The version before {feature} is live again at {host.name}. The database and the settings are "
        f"as they were. {current['main']} still has {feature}, so do not ship other work before this is "
        "settled: `/buildmax:build` has the problem repaired and shipped again."
    )


# The end


def _close(here, shown, let=()):
    """Show the user what is there, and forget the feature. Git keeps each branch that is not merged."""
    rows = log.rows(here.common_dir, here.feature)
    approved = [
        row["time"]
        for row in rows
        if row["action"] in ("approve spec", "small change") and row["outcome"] == "passed"
    ]
    begun = (approved or [rows[0]["time"]])[0]
    spent = datetime.now(timezone.utc) - datetime.fromisoformat(begun)
    saved = round(sum(row.get("saved_seconds", 0) for row in rows))
    text = END.format(
        feature=here.feature,
        main=here.name,
        shown=shown,
        lines="\n".join(f"- {line}" for line in [*here.current["release"]["lines"], *let]),
        begin="the request" if "small" in here.current else "the approved spec",
        time=f"{spent.days * 24 + spent.seconds // 3600} h {spent.seconds // 60 % 60} min",
        saved=f", and results that were reused saved {saved} s" if saved else "",
    )
    show.close(here.common_dir, here.feature)
    remove_folders(here.common_dir, here.feature)
    log.add(
        here.common_dir, here.feature, "ship", "passed", shown, seconds=round(spent.total_seconds())
    )
    block = progress.finish(here.common_dir, here.feature)  # Before its state is gone.
    state.close(here.common_dir, here.feature)
    # Git refuses each of these where it would lose something, and then it stays as it is.
    forward(here.common_dir, here.name, here.main)
    if ask_git(here.folder, "branch", "--show-current").stdout.strip() == here.branch:
        ask_git(here.folder, "switch", "-q", here.name)
    ask_git(here.common_dir, "worktree", "remove", own_folder(here.common_dir, here.feature))
    for branch in {
        here.branch,
        *(ticket.get("branch") for ticket in here.current["tickets"].values()),
    } - {None}:
        ask_git(here.common_dir, "branch", "-q", "-d", branch)
    return build.under(block, [text])
