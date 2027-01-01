import json
import os
import re
import select
import signal
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

import pytest

from buildmax import allow, build, helper, log, preview, progress, review, state

NAMES = ("CSV-1.1", "CSV-1.2", "CSV-2.1")
BUILDING = {"status": "building", "branch": "csv", "base": "x", "after": []}


class Feature:
    """A feature in the saved state, and a clock that the test moves."""

    def __init__(self, common_dir):
        self.common_dir, self.where, self.now = common_dir, (common_dir, "csv"), 1000.0
        state.create(*self.where)

    def building(self, *built, criteria=NAMES, **more):
        """Have these criteria built, and one ticket for all."""
        approved = {"objective": "x", **{id: f"Major | {id} SHALL | unit" for id in criteria}}
        with state.change(*self.where) as current:
            current.update(step="build", approved=approved, tickets={"T1": self.ticket(*criteria)})
            current.update(built={id: approved[id] for id in built}, **more)

    def ticket(self, *criteria, **more):
        return {**BUILDING, "criteria": list(criteria), **more}

    def set(self, **values):
        with state.change(*self.where) as current:
            current.update(values)

    def build_all(self):
        with state.change(*self.where) as current:
            build.finish_ticket(current, "T1")

    def look(self):
        """Return the block as the timer would show it now."""
        with state.change(*self.where) as current:
            return progress._block("csv", current).split("\n")


@pytest.fixture(autouse=True)
def no_session(tmp_path, monkeypatch):
    """Forget the Claude Code that runs these tests, and the watches of this computer."""
    monkeypatch.delenv("CLAUDE_PID", raising=False)
    (tmp_path / "watches").mkdir()
    monkeypatch.setenv("TMPDIR", str(tmp_path / "watches"))
    monkeypatch.setattr(progress.tempfile, "tempdir", str(tmp_path / "watches"))


@pytest.fixture
def csv(repo, monkeypatch):
    feature = Feature(repo.common_dir)
    monkeypatch.setattr(progress.time, "time", lambda: feature.now)
    return feature


def block(shown):
    """Return the lines of the block in what a stage script prints."""
    found = re.search(r"^[▓░]{20}  .*(?:\n.+)*", shown, re.MULTILINE)
    return found[0].split("\n") if found else None


def percent(lines):
    bar, number = re.fullmatch(r"(▓*░*)  (\d+)%", lines[0]).groups()
    assert len(bar) == 20
    assert bar.count("▓") == int(number) * 20 // 100
    return int(number)


def finding(**more):
    return {"text": "Major | It breaks. | none", "criteria": [], **more}


def test_a_spec_from_its_start_until_it_is_sound(csv):
    assert block(progress.work(*csv.where, "written")) == [
        "▓▓▓▓▓▓░░░░░░░░░░░░░░  33%",
        "Spec: csv, 0 min",
        "Done: the feature is open.",
        "Now: Claude writes the spec.",
        "Next: the check of the spec.",
    ]
    csv.now += 125
    assert (
        block(progress.work(*csv.where, "sound")) is None
    )  # Only the start and the timer show one.
    assert csv.look()[1:4] == [
        "Spec: csv, 2 min",
        "Done: the spec is written.",
        "Now: Claude repairs the spec.",
    ]
    done = block(progress.finish(*csv.where))
    assert done == [
        "▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓  100%",
        "Spec: csv, 2 min",
        "Done: the spec is sound.",
        "Next: the build, once you have approved the spec.",
    ]
    csv.now += 600
    assert block(progress.finish(*csv.where)) == done


def test_a_build_counts_its_criteria_the_review_and_the_preview(csv):
    csv.building("CSV-1.1")
    assert block(progress.work(*csv.where)) == [
        "▓▓▓▓░░░░░░░░░░░░░░░░  20%",
        "Build: csv, 0 min",
        "Done: 1 of 3 criteria are built.",
        "Now: CSV-1.2 and CSV-2.1 wait for a helper.",
        "Next: the review, then the preview.",
    ]
    csv.building(*NAMES)
    csv.build_all()
    assert percent(csv.look()) == 60
    assert csv.look()[3:] == ["Next: the review, then the preview."]
    progress.work(*csv.where, "preview", "the acceptance tests run")
    assert csv.look() == [
        "▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓░░░░  80%",
        "Build: csv, 0 min",
        "Done: 3 of 3 criteria are built and reviewed.",
        "Now: the acceptance tests run.",
        "Next: your test of the preview.",
    ]
    end = block(progress.finish(*csv.where))
    assert percent(end) == 100
    assert end[2:] == [
        "Done: 3 of 3 criteria are built and reviewed. The preview is open.",
        "Next: you test the preview. It ships when you accept.",
    ]


def test_helpers_of_several_tickets_are_named_and_a_stopped_one_is_not_at_work(csv):
    many = [f"CSV-1.{number}" for number in range(1, 6)]
    csv.building(criteria=many)
    begun = [f"{id} None" for id in many]
    tickets = {
        "T1": csv.ticket(*many[:2], begun=begun[:2]),
        "T2": csv.ticket(*many[2:4], begun=begun[2:4]),
        "T3": csv.ticket(many[4], begun=begun[4:], stopped="3 tries failed."),
    }
    csv.set(tickets=tickets)
    progress.work(*csv.where)
    assert csv.look()[3:] == [
        "Now: 2 helpers work on CSV-1.1, CSV-1.2 and 2 more.",
        "Next: your decision about T3.",
    ]


def test_the_bar_waits_while_findings_are_repaired(csv):
    csv.building(*NAMES)
    csv.build_all()
    progress.work(*csv.where, "preview", "the preview opens")
    assert percent(csv.look()) == 80

    texts = {id: finding(fix=True) for id in ("ACC-1.1", "ACC-1.2")}
    csv.set(review={"rounds": 1, "findings": texts})
    repair = csv.ticket("ACC-1.1", "ACC-1.2", begun=["ACC-1.1 None", "ACC-1.2 None"])
    csv.set(tickets={"T1": csv.ticket(status="done"), "R1": repair})
    progress.work(*csv.where)
    assert csv.look() == [
        "▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓░░░░  80%",
        "Build: csv, 0 min",
        "Done: 3 of 3 criteria are built. Settled findings: 0 of 2.",
        "Now: a helper repairs ACC-1.1 and ACC-1.2.",
        "Next: the review, then the preview.",
    ]
    with state.change(*csv.where) as current:
        build.finish_ticket(current, "R1", ["ACC-1.1"])
        current["approved"]["CSV-3.1"] = "Major | one more SHALL | unit"  # The spec grew.
    assert percent(csv.look()) == 80
    assert csv.look()[2] == "Done: 3 of 4 criteria are built. Settled findings: 1 of 2."


def test_a_small_change_has_no_review(csv):
    csv.building(criteria=["FIX-1.1"], small="do: x", review={"rounds": 0, "findings": {}})
    first = block(progress.work(*csv.where))
    assert (percent(first), first[1], first[4]) == (0, "Build: csv, 0 min", "Next: the preview.")
    csv.build_all()
    progress.work(*csv.where, "preview", "the acceptance tests run")
    assert percent(csv.look()) == 50
    assert csv.look()[2] == "Done: 1 of 1 criteria are built."


def test_the_clock_stops_while_a_build_waits_for_the_user(csv):
    csv.building("CSV-1.1", "CSV-1.2")
    progress.work(*csv.where)
    csv.now += 60
    shown = block(progress.wait(*csv.where, "your decision about T1"))
    assert shown == [
        "▓▓▓▓▓▓▓▓░░░░░░░░░░░░  40%",
        "Build: csv, 1 min",
        "Done: 2 of 3 criteria are built.",
        "Now: buildmax waits for your decision about T1.",
        "Next: the review, then the preview.",
    ]
    csv.now += 6000
    assert csv.look() == shown
    assert block(progress.work(*csv.where)) is None  # The same stage goes on.
    csv.now += 60
    assert csv.look()[1] == "Build: csv, 2 min"


def test_only_what_waits_for_the_user_is_their_decision(csv):
    csv.building(*NAMES)
    findings = {
        "REV-1.1": finding(accepted="it is rare"),
        "REV-2.1": finding(),
        "SEC-1.1": finding(waits=True),
        "INT-1.1": finding(fix=True),
    }
    merged = csv.ticket(status="done", stopped="Its branch is gone.")
    csv.set(review={"rounds": 2, "findings": findings}, tickets={"T1": merged})
    progress.work(*csv.where)
    assert csv.look()[2:] == [
        "Done: 3 of 3 criteria are built. Settled findings: 1 of 4.",
        "Now: INT-1.1 waits for a helper.",
        "Next: your decision about REV-2.1 and SEC-1.1.",
    ]


def test_ship_begins_at_the_acceptance_and_a_repair_stays_in_it(csv):
    csv.building(*NAMES, preview={"outcome": None})
    csv.build_all()
    progress.finish(*csv.where)
    csv.set(preview={"outcome": "accepted"})
    assert block(progress.work(*csv.where, "checks", "the last checks run")) == [
        "░░░░░░░░░░░░░░░░░░░░  0%",
        "Ship: csv, 0 min",
        "Done: you accepted the preview.",
        "Now: the last checks run.",
        "Next: the changelog entry, then the merge.",
    ]
    progress.work(*csv.where, "entry")
    assert percent(csv.look()) == 20
    begun = csv.ticket("MRG-1.1", begun=["MRG-1.1 None"])
    csv.set(review={"rounds": 1, "findings": {"MRG-1.1": finding(fix=True)}})
    csv.set(tickets={"T1": csv.ticket(status="done"), "R1": begun})
    progress.work(*csv.where)
    assert percent(csv.look()) == 20
    assert csv.look()[1:4] == [
        "Ship: csv, 0 min",
        "Done: you accepted the preview.",
        "Now: a helper repairs MRG-1.1.",
    ]
    csv.set(step="ship", tickets={})
    for step, number in (("live", 60), ("tried", 80)):
        progress.work(*csv.where, step)
        assert percent(csv.look()) == number
    assert percent(block(progress.finish(*csv.where))) == 100


def test_another_preview_after_a_repair_in_ship_is_a_build_with_updates(csv):
    csv.building(*NAMES, preview={"outcome": "accepted"})
    progress.work(*csv.where, "checks")
    progress.work(*csv.where, "preview", "the acceptance tests run")
    csv.now += 300
    assert progress._due(*csv.where) is True
    shown = progress._mark(*csv.where).split("\n")
    assert (percent(shown), shown[1]) == (80, "Build: csv, 5 min")


def test_a_changed_spec_or_a_refused_preview_is_a_build_again(csv):
    csv.building(*NAMES, preview={"outcome": "accepted"})
    progress.work(*csv.where, "checks")
    csv.set(preview={"outcome": "failed"})
    assert block(progress.work(*csv.where))[1] == "Build: csv, 0 min"
    progress.finish(*csv.where)
    again = block(progress.work(*csv.where))
    assert (percent(again), again[1]) == (60, "Build: csv, 0 min")

    csv.building("CSV-1.1", preview={"outcome": "accepted"})
    assert percent(block(progress.finish(*csv.where))) == 100
    assert csv.look()[1] == "Build: csv, 0 min"


def test_what_a_script_did_is_not_shown_after_it_was_killed(csv):
    code = """
import sys
from buildmax import progress
progress.work(sys.argv[1], "csv", "checks", "the last checks run")
"""
    csv.building(*NAMES, preview={"outcome": "accepted"})
    subprocess.run([sys.executable, "-c", code, csv.common_dir], check=True)
    assert [line.split(":")[0] for line in csv.look()[1:]] == ["Ship", "Done", "Next"]


def test_the_block_reads_what_the_real_scripts_save(opened):
    made = opened(tickets=None)

    def look():
        with state.change(*made.where) as current:
            return progress._block("feature", current).split("\n")

    progress.work(*made.where)
    helper.begin(made.work("T1", "CSV-1.1"), "brief")
    assert look()[3] == "Now: a helper works on CSV-1.1."
    with state.change(*made.where) as current:
        build.finish_ticket(current, "T1")
    commit = re.search(r"report feature (\w+)", review.brief(*made.where))[1]
    assert look()[3:] == ["Now: the reviewer looks at the code, in round 1.", "Next: the preview."]
    review.report(*made.where, commit, "none")
    assert look()[2:] == [
        "Done: 3 of 3 criteria are built.",
        "Next: the preview.",
    ]
    with state.change(*made.where) as current:
        step = {"do": "x", "see": "y", "covers": "CSV-1.1", "mark": None}
        current["preview"] = {"commit": commit, "outcome": None, "url": "x", "steps": [step]}
        current["preview"].update(process=None, folder="/none", number=1)
    assert block(preview.take_results(*made.where, commit, None))[1] == "Ship: feature, 0 min"


def test_a_fault_never_reaches_the_stage(csv):
    def call_all(*where):
        return progress.work(*where), progress.wait(*where, "you"), progress.finish(*where)

    assert call_all(csv.common_dir, "gone") == ("", "", "")
    before = state.load(csv.common_dir)
    assert progress.work(*csv.where, "no such step") == ""
    assert state.load(csv.common_dir) == before
    assert "no such step" in log.rows(*csv.where)[-1]["detail"]
    Path(csv.common_dir, "buildmax/state.json").write_text("{")
    assert call_all(*csv.where) == ("", "", "")


# The timer

QUICK = """
import sys
from buildmax import progress
progress.EVERY, progress.PAUSE = 0.2, 0.02
progress.timer(sys.argv[1], "csv")
"""


@pytest.fixture
def timers(repo):
    """Return a function that starts a timer with a short interval, for a feature that is at work."""
    feature, started = Feature(repo.common_dir), []
    feature.building("CSV-1.1")
    progress.work(*feature.where)

    def start():
        command = [sys.executable, "-c", QUICK, repo.common_dir]
        pipes = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
        started.append(subprocess.Popen(command, text=True, **pipes))
        return started[-1]

    start.feature = feature
    yield start
    for process in started:
        process.kill()
        process.communicate()


def read_block(timer):
    return [timer.stdout.readline().rstrip("\n") for _ in range(5)]


def test_the_timer_shows_blocks_until_the_stage_waits(timers):
    timer = timers()
    first = read_block(timer)
    assert (percent(first), first[1]) == (20, "Build: csv, 0 min")
    assert state.load(timers.feature.common_dir)["csv"]["progress"]["marks"] >= 1
    read_block(timer)
    progress.wait(*timers.feature.where, "you")
    _, noise = timer.communicate(timeout=5)
    assert (timer.returncode, noise) == (0, "")
    late = timers()
    assert late.communicate(timeout=5) == ("", "")  # Nothing goes on, so nothing comes.
    assert "Monitor" in progress.work(*timers.feature.where)
    assert percent(read_block(timers())) == 20


def test_one_timer_runs_for_a_feature_and_a_killed_one_leaves_its_place(timers):
    both = [timers(), timers()]
    while all(each.poll() is None for each in both):
        time.sleep(0.01)
    [runs] = [each for each in both if each.poll() is None]
    [other] = [each for each in both if each is not runs]
    assert other.communicate() == ("", "")
    read_block(runs)
    assert progress.work(*timers.feature.where) == ""  # No second command.
    runs.kill()
    runs.wait()
    assert "Monitor" in progress.work(*timers.feature.where)
    assert percent(read_block(timers())) == 20


def test_a_damaged_state_is_waited_out_and_a_missing_one_ends_the_timer(timers):
    timer = timers()
    read_block(timer)
    path = Path(timers.feature.common_dir, "buildmax/state.json")
    good = path.read_text()
    path.write_text('{"csv": {')
    time.sleep(0.3)
    assert timer.poll() is None
    path.write_text(good)
    shown = [read_block(timer) for _ in range(3)]
    assert all(percent(each) == 20 for each in shown)
    path.unlink()
    assert timer.communicate(timeout=5)[1] == ""
    assert timer.returncode == 0


def test_a_cancelled_build_ends_the_timer_by_itself(csv):
    csv.building()
    block(progress.work(*csv.where))
    csv.now += 299
    assert progress._due(*csv.where) is False
    csv.now += 1
    assert progress._due(*csv.where) is True
    assert progress._mark(*csv.where).split("\n")[1] == "Build: csv, 5 min"
    assert progress._due(*csv.where) is False
    csv.set(step="spec", tickets={})
    assert progress._due(*csv.where) is None


def test_the_printed_command_is_allowed_and_runs(csv, repo):
    shown = progress.work(*csv.where)
    command = shown.split("\n")[-1].strip()
    given = {"command": command, "description": "x", "timeout_ms": 1800000}
    call = {"tool_name": "Monitor", "tool_input": given, "cwd": str(repo.folder)}
    assert allow.is_allowed(json.loads(json.dumps(call)))
    progress.finish(*csv.where)
    done = subprocess.run(
        ["/bin/sh", "-c", command],
        cwd=repo.folder,
        capture_output=True,
        check=True,
        env={**os.environ, "LC_ALL": "C"},
    )
    assert (done.stdout, done.stderr) == (b"", b"")


# The session watch

LOOKS_OFTEN = """
import sys
from buildmax import progress
progress.PAUSE = 0.02
"""
WATCH = LOOKS_OFTEN + "progress.watch(sys.argv[1])"
TIMER = LOOKS_OFTEN + "progress.timer(sys.argv[1], 'csv')"
PARENT = """
import subprocess, sys
subprocess.Popen([sys.executable, "-c", *sys.argv[1:]])
input()
"""


class Sessions:
    """Claude Code sessions on one computer. The test itself is in one of them at a time."""

    def __init__(self, repo, monkeypatch):
        self.repo, self.monkeypatch, self.started = repo, monkeypatch, []

    def enter(self, number):
        self.monkeypatch.setenv("CLAUDE_PID", str(number))

    def start(self, *command):
        pipes = dict.fromkeys(("stdin", "stdout", "stderr"), subprocess.PIPE)
        self.started.append(subprocess.Popen(command, start_new_session=True, **pipes))
        return self.started[-1]

    def watch(self, number, folder=None, seen=True):
        """Start the watch of a session, and wait until `work` can see it."""
        self.enter(number)
        watch = self.start(sys.executable, "-c", WATCH, str(folder or self.repo.folder))
        if seen:
            until(lambda: progress._is_watched(self.repo.common_dir))
        return watch

    def timer(self):
        return self.start(sys.executable, "-c", TIMER, self.repo.common_dir)

    def work(self, feature="csv"):
        """Let the work go on, and return whether that asks for a timer."""
        return "Monitor" in progress.work(self.repo.common_dir, feature)

    def five_minutes(self, feature="csv"):
        with state.change(self.repo.common_dir, feature) as current:
            current["progress"]["since"] -= progress.EVERY


@pytest.fixture
def sessions(repo, monkeypatch):
    sessions = Sessions(repo, monkeypatch)
    yield sessions
    for process in sessions.started:
        with suppress(ProcessLookupError, PermissionError):  # Also what it started itself.
            os.killpg(process.pid, signal.SIGKILL)
        process.communicate()


@pytest.fixture
def building(sessions):
    feature = Feature(sessions.repo.common_dir)
    feature.building("CSV-1.1")
    return feature


def until(is_so):
    end = time.monotonic() + 10
    while not is_so():
        assert time.monotonic() < end
        time.sleep(0.01)


def message(process):
    """Return what comes at once, as Claude Code takes it."""
    assert select.select([process.stdout], [], [], 10)[0]
    return os.read(process.stdout.fileno(), 65536).decode()


def is_silent(*processes):
    pipes = [pipe for each in processes for pipe in (each.stdout, each.stderr)]
    return not select.select(pipes, [], [], 0.3)[0] and all(
        each.poll() is None for each in processes
    )


def files_in(folder):
    return {path: path.stat().st_mtime_ns for path in folder.rglob("*")}


def test_the_watch_is_silent_while_a_stage_waits_and_goes_on_by_itself(sessions, building):
    watch = sessions.watch(1001)
    assert not sessions.work()
    assert is_silent(watch)
    sessions.five_minutes()
    told, *lines = message(watch).splitlines()
    assert told.startswith("buildmax progress, ")
    assert (percent(lines), lines[1]) == (20, "Build: csv, 5 min")
    progress.wait(*building.where, "you")
    assert is_silent(watch)
    assert not sessions.work()
    sessions.five_minutes()
    assert "Build: csv, 10 min" in message(watch)
    progress.finish(*building.where)
    assert is_silent(watch)


def test_only_the_session_that_does_the_work_shows_it_and_only_once(sessions, building):
    one, two = sessions.watch(1001), sessions.watch(1002)
    for number, at_work in ((1001, one), (1002, two), (1001, one)):
        sessions.enter(number)
        assert not sessions.work()
        sessions.five_minutes()
        assert message(at_work).count("Build: csv") == 1
        assert is_silent(one, two)


def test_each_feature_of_a_session_is_due_on_its_own(sessions, building):
    watch = sessions.watch(1001)
    state.create(sessions.repo.common_dir, "pdf")
    assert not sessions.work()
    assert not sessions.work("pdf")
    for feature in ("pdf", "csv"):
        sessions.five_minutes(feature)
        assert f": {feature}, 5 min" in message(watch)
        assert is_silent(watch)


def test_work_asks_for_a_timer_where_no_watch_of_its_session_runs(sessions, building, tmp_path):
    sessions.enter(1001)
    assert sessions.work()  # None ever ran.
    watch = sessions.watch(1001)
    assert not sessions.work()
    sessions.enter(1002)
    assert sessions.work()
    sessions.monkeypatch.delenv("CLAUDE_PID")
    assert sessions.work()
    sessions.enter(1001)
    watch.kill()
    watch.wait()
    assert sessions.work()
    (tmp_path / "other").mkdir()
    subprocess.run(["git", "init", "-q", str(tmp_path / "other")], check=True)
    sessions.watch(1001, tmp_path / "other", seen=False)
    until(lambda: progress._is_watched(str(tmp_path / "other/.git")))
    assert sessions.work()  # The session is in another project.
    timer = sessions.timer()
    sessions.five_minutes()
    assert "Build: csv, 5 min" in message(timer)


def test_the_watch_leaves_a_project_without_buildmax_as_it_is(sessions, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    before = files_in(sessions.repo.folder)
    watch = sessions.watch(1001)
    outside = sessions.watch(1002, plain, seen=False)
    assert is_silent(watch, outside)
    assert files_in(sessions.repo.folder) == before
    assert files_in(plain) == {}
    assert [path.stat().st_size for path in (tmp_path / "watches").iterdir()] == [0]

    sessions.enter(1001)  # Buildmax is new in the one, and git in the other.
    state.create(sessions.repo.common_dir, "csv")
    assert not sessions.work()
    subprocess.run(["git", "init", "-q", str(plain)], check=True)
    sessions.enter(1002)
    until(lambda: progress._is_watched(str(plain / ".git")))


def test_the_watch_ends_when_claude_code_is_killed(sessions):
    sessions.enter(1001)
    command = [sys.executable, "-c", PARENT, WATCH, str(sessions.repo.folder)]
    claude = sessions.start(*command)
    until(lambda: progress._is_watched(sessions.repo.common_dir))
    claude.kill()
    assert claude.communicate(timeout=10) == (b"", b"")  # The watch has the same pipes.
    assert not progress._is_watched(sessions.repo.common_dir)


def test_the_watch_ends_silently_when_nobody_reads_it(sessions, building):
    watch = sessions.watch(1001)
    sessions.work()
    watch.stdout.close()
    sessions.five_minutes()
    assert (watch.wait(timeout=10), watch.stderr.read()) == (0, b"")


def test_a_damaged_state_is_waited_out_by_the_watch(sessions, building):
    watch = sessions.watch(1001)
    sessions.work()
    sessions.five_minutes()
    message(watch)
    path = Path(building.common_dir, "buildmax/state.json")
    good = path.read_text()
    path.write_text('{"csv": {')
    assert is_silent(watch)
    assert progress.work(*building.where) == ""
    path.write_text(good)
    sessions.five_minutes()
    assert "Build: csv, 10 min" in message(watch)


def test_a_fault_in_the_watch_is_logged_once_and_the_timer_takes_over(sessions, building):
    watch = sessions.watch(1001)
    sessions.work()
    with state.change(*building.where) as current:
        current["progress"]["marks"] = "x"
    until(lambda: not progress._is_watched(building.common_dir))
    assert is_silent(watch)
    [row] = [each for each in log.rows(*building.where) if each["action"] == "crash"]
    assert "TypeError" in row["detail"]
    assert sessions.work()


def test_a_watch_that_cannot_take_its_place_is_silent_and_leaves_no_file(sessions):
    Path(progress._watches()).mkdir()
    before = files_in(sessions.repo.folder)
    watch = sessions.watch(1001, seen=False)
    assert is_silent(watch)
    assert files_in(sessions.repo.folder) == before
    state.create(sessions.repo.common_dir, "csv")
    assert sessions.work()


def test_a_timer_makes_room_for_the_watch_and_nothing_shows_twice(sessions, building):
    sessions.enter(1001)
    assert sessions.work()
    timer = sessions.timer()
    sessions.five_minutes()
    assert "5 min" in message(timer)
    watch = sessions.watch(1001)
    assert timer.communicate(timeout=10) == (b"", b"")
    assert is_silent(watch)
    with open(progress._lock_path(*building.where), "w") as file:
        until(lambda: progress.take(file))
        sessions.five_minutes()
        assert is_silent(watch)  # As long as a timer could show it.
    assert "10 min" in message(watch)
    assert progress._mark(*building.where) == ""


def test_a_timer_ends_when_another_session_takes_over(sessions, building):
    sessions.enter(1001)
    sessions.work()
    timer = sessions.timer()
    sessions.five_minutes()
    message(timer)
    sessions.enter(1002)
    sessions.work()
    assert timer.communicate(timeout=10) == (b"", b"")
