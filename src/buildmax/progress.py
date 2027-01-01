"""The progress block of a stage, and the timer that shows it every 5 minutes of work:

    ▓▓▓▓▓▓▓▓▓▓▓▓░░░░░░░░  60%
    Build: csv-export, 15 min
    Done: 4 of 7 criteria are built.
    Now: a helper works on CSV-2.1 and CSV-2.2.
    Next: the review, then the preview.

The stage scripts call `work`, `wait` and `finish`, and print what these return. A fault in here never
reaches them: it goes to the log, and there is no block. None of the three may be called inside
`state.change`, because each of them takes the same lock.

Two things can show the block while work goes on. Both print nothing else, because each line wakes the
main thread:

- The session watch, which Claude Code starts with each session (see plugin.json) and never ends before
  it. It shows every feature that its own session works on.
- The timer of one feature, in the Monitor tool, which Claude Code ends after 30 minutes. `work` asks for
  it only where no session watch runs, as in a `claude -p` run.
"""

import fcntl
import functools
import os
import sys
import tempfile
import time
import zlib
from contextlib import suppress
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import build, crash, state
from buildmax.state import StateError, change

EVERY = 300  # Seconds of work between two blocks.
PAUSE = 5  # Seconds until the timer looks again.
WIDTH = 20
SHOW = "Show the user this block first, exactly as it is, in a code block:\n\n{}\n"
# At the start of a build or a ship. What Claude shows before it starts agents is often left out, and
# the last message of a turn is not.
SHOW_LAST = (
    "First do all that comes below. When the agents or the background command are started, end your "
    "turn with this block as your whole message, exactly as it is, in a code block. Do not show it "
    "before that, and add nothing:\n\n{}\n"
)
TIMER = (
    "Start this command with the Monitor tool, as it is, with a timeout_ms of 1800000. Show the user "
    "each block that it prints, exactly as it is, in a code block. Start it again only when it was "
    "stopped at its time limit. When it ends by itself, do nothing, and do not tell the user:\n   {} {}"
)
# The watch says it with each block, because the instructions of the stage can be hours ago.
WATCHED = (
    "buildmax progress, which the user asked to see. Show it exactly as it is, in a code block, and "
    "add nothing:\n{}\n"
)
COMMAND = f'python3 -I -S "{os.path.abspath(__file__)}"'
# For each step: what is done before it, who is at it while no script runs, and what comes next. The
# steps of a build are its criteria, the review and the preview.
STEPS = {
    "spec": {
        "written": ("the feature is open", "Claude writes the spec", "the check of the spec"),
        "sound": ("the spec is written", "Claude repairs the spec", "your approval"),
    },
    "ship": {
        "checks": ("you accepted the preview", "", "the changelog entry, then the merge"),
        "entry": ("the last checks are over", "Claude writes the changelog entry", "the merge"),
        "merge": ("the changelog entry is written", "", "the release, if the project has one"),
        "live": ("it is merged", "", "a try of the new version"),
        "tried": ("it is merged, and the new version is out", "", "the end of this feature"),
    },
}


def _harmless(action):
    """Log a fault and return no text, because a stage goes on without its progress."""

    @functools.wraps(action)
    def run(common_dir, feature, *args, **more):
        try:
            return action(common_dir, feature, *args, **more)
        except Exception as error:  # noqa: BLE001 - whatever went wrong.
            crash.told(error, common_dir, (feature,))
            return ""

    return run


@_harmless
def work(common_dir, feature, step=None, now=None):
    """Note that the work goes on. Return the block when a stage begins, and the command of the timer
    when nothing else shows the progress.

    `step` is the one that comes now: one of STEPS, or "preview" when the review of a build is over.
    `now` is what this script itself does, as in "the acceptance tests run". It holds until the next
    call, or until this process ends.
    """
    with change(common_dir, feature) as current:
        before, kept = current.get("progress"), _kept(current, step)
        kept.pop("waits", None)
        kept.update(step=step, now=now, process=os.getpid(), claude=_claude())
        kept.setdefault("since", time.time())
        show = SHOW if kept["stage"] == "spec" else SHOW_LAST  # A spec is written in the same turn.
        shown = [show.format(_block(feature, current))] if kept is not before else []
    if not _is_watched(common_dir):
        with open(_lock_path(common_dir, feature), "w") as file:
            if take(file):
                shown.append(TIMER.format(COMMAND, feature))
    return "\n".join(shown)


@_harmless
def wait(common_dir, feature, reason):
    """Stop the clock, because nothing goes on without the user. Return the block.

    `reason` is what buildmax waits for, as in "your decision about T1".
    """
    with change(common_dir, feature) as current:
        kept = _kept(current)
        _stop_clock(kept)
        kept["waits"] = reason
        return SHOW.format(_block(feature, current))


@_harmless
def finish(common_dir, feature):
    """Note that the stage is finished: the spec is sound, the preview is open, or all is shipped.

    Return the block, also when this was noted before. The next `work` begins the stage again.
    """
    with change(common_dir, feature) as current:
        kept = _kept(current, again=False)
        _stop_clock(kept)
        kept.pop("waits", None)
        kept["finished"] = True
        return SHOW.format(_block(feature, current))


def _stage(current, step=None):
    """Return the stage as the user sees it: shipping begins when they accept the preview.

    `step` is the one that comes now. The user can also let a feature ship without a preview, which
    shows in its steps.
    """
    if current["step"] != "build":
        return current["step"]
    if step == "preview":  # Also another one, after a repair of the last checks.
        return "build"
    outcome = (current.get("preview") or {}).get("outcome")
    last = step or (current.get("progress") or {}).get("step")
    accepted = outcome == "accepted" or (last in STEPS["ship"] and outcome != "failed")
    # A changed spec leads to another preview. A repair of the last checks belongs to them.
    return "ship" if accepted and not _criteria(current)[1] else "build"


def _kept(current, step=None, *, again=True):
    """Return what is kept of this stage. Another stage starts anew, and so does a finished one."""
    kept, stage = current.get("progress"), _stage(current, step)
    if not kept or kept["stage"] != stage or (again and "finished" in kept):
        kept = current["progress"] = {"stage": stage, "best": 0, "worked": 0, "marks": 0}
    return kept


def _stop_clock(kept):
    kept["worked"] = _worked(kept)
    kept.pop("since", None)


def _worked(kept):
    """Return the seconds of work in this stage."""
    now = time.time()
    return kept["worked"] + max(0, now - kept.get("since", now))


# The block


def _block(feature, current):
    """Return the block, and keep the highest bar so far."""
    kept = current["progress"]
    done, total, lines = (_of_build if kept["stage"] == "build" else _of_steps)(current, kept)
    if "finished" in kept:
        kept["best"] = 100
    elif "waits" in kept:
        lines["Now"] = f"buildmax waits for {kept['waits']}"
    else:
        lines["Now"] = _now(current, kept)
        if kept["stage"] == "ship" and not lines["Now"]:  # Then this step is still to come.
            names = [*STEPS["ship"]]
            before = names.index(kept.get("step") or names[0]) - 1
            lines["Next"] = STEPS["ship"][names[before]][2] if before >= 0 else "the last checks"
        asked = kept["stage"] != "spec" and _undecided(current)
        if asked:
            lines["Next"] = f"your decision about {_list(asked)}"
    kept["best"] = max(kept["best"], 100 * done // total)
    full = WIDTH * kept["best"] // 100
    return "\n".join(
        [
            f"{'▓' * full}{'░' * (WIDTH - full)}  {kept['best']}%",
            f"{kept['stage'].capitalize()}: {feature}, {int(_worked(kept) // 60)} min",
            *(f"{name}: {lines[name]}." for name in ("Done", "Now", "Next") if lines.get(name)),
        ]
    )


def _of_steps(current, kept):
    """Return how many steps of a spec or a ship are done, how many there are, and the lines."""
    steps = STEPS[kept["stage"]]
    name = kept.get("step") or next(iter(steps))
    done, _, after = steps[name]
    opened = kept["stage"] == "spec"  # That is a step too, and done by the script that says so.
    if "finished" in kept:
        done, after = "it is merged", ""
        if opened:
            done, after = "the spec is sound", "the build, once you have approved the spec"
    return [*steps].index(name) + opened, len(steps) + opened, {"Done": done, "Next": after}


def _of_build(current, kept):
    """Return the same of a build."""
    names, left = _criteria(current)
    small, over = "small" in current, kept.get("step") == "preview"
    built = len(names) - len(left)
    done = f"{built} of {len(names)} criteria are built"
    review = current.get("review", {"rounds": 0, "findings": {}})
    found = review["findings"]
    if found:
        still = {*build.to_build(current), *(id for id in found if "waits" in found[id])}
        settled = sum(id not in still for id in found)
        done += f". Settled findings: {settled} of {len(found)}"
    elif over and not small:
        done += " and reviewed"
    after = "the review, then the preview"
    passed = review["rounds"] and not found
    if small or passed or _in_review(review) or review["rounds"] >= build.ROUNDS:
        after = "the preview"
    if over:
        after = "your test of the preview"
    if "finished" in kept:
        done, after = (
            f"{done}. The preview is open",
            "you test the preview. It ships when you accept",
        )
    return built + (over and not small), len(names) + 2 - small, {"Done": done, "Next": after}


def _criteria(current):
    """Return the criteria of a feature, and those that are not built."""
    approved, left = current["approved"], build.to_build(current)
    names = [id for id, text in approved.items() if "." in id and not text.startswith("Retired |")]
    return names, [id for id in names if id in left]


def _now(current, kept):
    """Return what goes on now, or nothing when the state does not show it."""
    if kept.get("now") and _is_alive(kept["process"]):
        return kept["now"]
    if kept["stage"] != "spec":
        review, left = current.get("review", {}), build.to_build(current)
        tickets = [each for each in current["tickets"].values() if each["status"] != "done"]
        begun = [
            [id for id in each["criteria"] if id in left and id in _begun(each)]
            for each in tickets
            if not each.get("stopped")
        ]
        names, count = [id for own in begun for id in own], sum(map(bool, begun))
        if names:
            who = f"{count} helpers" if count > 1 else "a helper"
            does = "repair" if all(id in review.get("findings", {}) for id in names) else "work"
            return f"{who} {does}{'s' * (count == 1)} {'on ' * (does == 'work')}{_list(names)}"
        if _in_review(review):
            return f"the reviewer looks at the code, in round {review['rounds'] + 1}"
        held = {*_undecided(current)}
        held |= {id for each in tickets if each.get("stopped") for id in each["criteria"]}
        names = [id for id in left if id not in held]
        if names:
            return f"{_list(names)} {'wait' if len(names) > 1 else 'waits'} for a helper"
    step = kept.get("step") or ("written" if kept["stage"] == "spec" else None)
    return STEPS.get(kept["stage"], {}).get(step, ("", "", ""))[1]


def _begun(ticket):
    return {each.split()[0] for each in ticket.get("begun", ())}


def _is_stopped(ticket):  # One that was merged by hand keeps the reason.
    return bool(ticket.get("stopped")) and ticket["status"] != "done"


def _in_review(review):
    """Return whether a reviewer began, and did not report yet."""
    last = review.get("time")
    return review.get("started", 0) > (datetime.fromisoformat(last).timestamp() if last else 0)


def _undecided(current):
    """Return the tickets that stopped, and the findings that only the user can settle."""
    review = current.get("review", {"rounds": 0, "findings": {}})
    findings, left = review["findings"], build.to_build(current)
    last = review["rounds"] >= build.ROUNDS
    return [
        *(id for id, each in current["tickets"].items() if _is_stopped(each)),
        *(
            id
            for id, found in findings.items()
            if "waits" in found or (last and id in left and "fix" not in found)
        ),
    ]


def _list(names):
    if len(names) > 3:
        names = [*names[:2], f"{len(names) - 2} more"]
    return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]]))


def _is_alive(process):
    try:
        os.kill(process, 0)
    except OSError:
        return False
    return True


# The timer and the watch


def timer(common_dir, feature):
    """Print a block for every 5 minutes of work, until the stage waits for the user or is finished.

    Ends at once when another timer runs for this feature, or when the session watch shows it: the watch
    can start a moment later than the first work of a session.
    """
    # Asked again without the lock: `work` starts no timer as long as this one holds it.
    while _due(common_dir, feature) is not None:
        with open(_lock_path(common_dir, feature), "w") as file:
            # More than once, because others hold the lock for a moment: `work` and the watch.
            if not any(take(file) or time.sleep(0.05) for _ in range(5)):
                return
            while (due := _due(common_dir, feature)) is not None:
                if _is_watched(common_dir):
                    return
                shown = due and _mark(common_dir, feature)
                if shown:
                    print(shown, flush=True)
                time.sleep(PAUSE)


def watch(folder):
    """Print a block for every 5 minutes of work on each feature of this session, until it ends.

    Claude Code ends this process with the session. When Claude Code is killed it cannot, and then this
    process gets another parent. After a fault it stays and does nothing, because its end could be told
    to the user.
    """
    parent, looks = os.getppid(), _looks(folder)
    with suppress(BrokenPipeError):  # Nobody reads it any more.
        while os.getppid() == parent:
            next(looks, None)
            time.sleep(PAUSE)


def _looks(folder):
    """Look once at the features for each `next`. The first fault is logged, and is the end."""
    common_dir = feature = ""
    try:
        if not _claude():  # An older Claude Code. Then the sessions cannot be told apart.
            return
        while not (common_dir := next(state.common_dirs(folder), "")):
            yield
        with open(_watches(), "a") as file:
            while not _take_place(file, fcntl.LOCK_EX, common_dir):
                yield
            while True:
                os.utime(file.fileno())  # The system deletes temporary files that look unused.
                with suppress(StateError):  # Somebody may repair the file, as in `_due`.
                    for feature in state.load(common_dir):
                        _show_due(common_dir, feature)
                yield
    except BrokenPipeError:
        raise
    except Exception as error:  # noqa: BLE001 - whatever went wrong.
        if feature:  # Else the log could be the first file of buildmax in this project.
            crash.told(error, common_dir, (feature,))


def _show_due(common_dir, feature):
    """Print the block of a feature if it is time, and no timer runs that shows it."""
    if not _due(common_dir, feature):
        return
    with open(_lock_path(common_dir, feature), "w") as file:
        shown = take(file) and _mark(common_dir, feature)
    if shown:  # In one piece, because Claude Code takes what comes together as one message.
        os.write(sys.stdout.fileno(), WATCHED.format(shown).encode())


def _due(common_dir, feature):
    """Return whether it is time for a block, or None when no work goes on in this session."""
    try:
        current = state.load(common_dir).get(feature)
    except StateError:  # Somebody may repair the file. The scripts of the stage tell about it.
        return False
    return _is_due(current)


def _is_due(current):
    kept = current and current.get("progress")
    if not kept or "since" not in kept:
        return None
    # A cancelled build is at its spec again, and did not say that it ends.
    if current["step"] == "spec" and kept["stage"] != "spec":
        return None
    if _claude() and kept.get("claude") != _claude():  # Another session has taken over the work.
        return None
    return _worked(kept) // EVERY > kept["marks"]


def _mark(common_dir, feature):
    """Return the block that is due, and keep that it was shown, for whoever looks next."""
    try:
        with change(common_dir, feature) as current:
            if not _is_due(current):  # Since a moment ago.
                return ""
            kept = current["progress"]
            kept["marks"] = _worked(kept) // EVERY
            return _block(feature, current)
    except StateError:
        return ""


def _claude():
    """Return the process number of this session's Claude Code, which all that it starts is told.

    The ID of a session is no use here: after /clear the watch still has the old one.
    """
    return os.environ.get("CLAUDE_PID")


def _watches():
    """Return the file in which every session watch of this user holds its place.

    It is not in the project, so that `work` finds the watch also when buildmax is new there, and a
    project without buildmax stays as it is. The file stays empty, and there is only one.
    """
    return os.path.join(tempfile.gettempdir(), f"buildmax-watches-{os.getuid()}")


def _take_place(file, kind, common_dir):
    """Return whether the place of this session and project was free.

    The place is one byte, far behind the end of the file. The system frees it as it does in `take`.
    """
    place = zlib.crc32(f"{_claude()} {common_dir}".encode())
    try:
        fcntl.lockf(file, kind | fcntl.LOCK_NB, 1, place)
    except (BlockingIOError, PermissionError):  # It depends on the system which one.
        return False
    return True


def _is_watched(common_dir):
    """Return whether a watch of this session looks at this project."""
    try:
        with open(_watches()) as file:
            return bool(_claude()) and not _take_place(file, fcntl.LOCK_SH, common_dir)
    except OSError:  # No watch ever ran.
        return False


def _lock_path(common_dir, feature):
    return os.path.join(common_dir, "buildmax", f"timer-{feature}.lock")


def take(file):
    """Return whether the lock was free. The system drops it when the process ends, also if killed."""
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


if __name__ == "__main__" and sys.argv[1:] == ["--watch"]:  # No feature can have this name.
    watch(os.getcwd())
elif __name__ == "__main__":
    _harmless(timer)(next(state.common_dirs(os.getcwd()), ""), *sys.argv[1:])
