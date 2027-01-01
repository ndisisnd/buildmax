import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import SPEC, Programs

from buildmax import approve, branches, build, decide, log, progress, state

SCRIPT = Path(build.__file__)
CALM = SPEC.replace("Journey: critical", "Journey: not critical")
MAJOR = CALM.replace("| Critical |", "| Major |")


def planned(*criteria, after=(), rule="none", why="It changes one screen."):
    after = list(after)
    return {"title": "A", "criteria": list(criteria), "after": after, "rule": rule, "why": why}


ONE = [planned("CSV-1.1", "CSV-1.2", "CSV-1.3")]
TWO = [planned("CSV-1.1"), planned("CSV-1.2", "CSV-1.3")]


def split(repo, tickets):
    build.start_build(repo.common_dir, "feature", tickets)
    return saved(repo)


def saved(repo):
    return state.load(repo.common_dir)["feature"]["tickets"]


def start(repo, ticket_id):
    return Path(branches.start_ticket(repo.common_dir, "feature", ticket_id))


def next_steps(repo):
    return build.next_steps(repo.common_dir, "feature")


def finish(repo, ticket_id, names=None):
    with state.change(repo.common_dir, "feature") as current:
        build.finish_ticket(current, ticket_id, names)


def git(folder, *args):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    result = subprocess.run(
        ["git", *identity, *args], cwd=folder, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def work_in(folder):
    (folder / "work").write_text("work")
    git(folder, "add", "work")
    git(folder, "commit", "-q", "-m", "work")


@pytest.fixture
def open_build(repo):
    repo.approved_spec()
    split(repo, TWO)
    return repo


# The split into tickets


def test_a_build_starts_only_on_a_committed_spec_that_the_user_approved(repo):
    state.create(repo.common_dir, "feature")

    def refused(reason):
        with pytest.raises(state.StateError, match=reason):
            split(repo, ONE)
        assert state.load(repo.common_dir)["feature"]["step"] == "spec"

    refused("no spec")
    repo.write_spec(SPEC.replace("| Minor |", "| |"))
    refused("problems")
    repo.write_spec()
    refused("Ask the user to approve")
    approve.approve(repo.common_dir, "feature")
    repo.git("reset", "-q", "HEAD^")
    refused("Commit .*docs/")
    approve.approve(repo.common_dir, "feature")
    repo.write_spec(SPEC.replace("every payment", "each payment"))
    refused("Ask the user to approve")
    repo.write_spec()
    # Without it in the ticket's folder, prek stops every commit there.
    (repo.folder / "prek.toml").write_text("")
    refused("Commit .*prek.toml")

    repo.commit("prek.toml")
    split(repo, ONE)
    assert state.load(repo.common_dir)["feature"]["step"] == "build"


def test_a_ticket_keeps_its_criteria_and_what_it_waits_for(repo):
    repo.approved_spec(MAJOR)
    tickets = split(repo, [planned("CSV-1.1"), planned("CSV-1.2", "CSV-1.3", after=["T1"])])
    assert list(tickets) == ["T1", "T2"]
    assert tickets["T2"] == {
        "status": "todo",
        "title": "A",
        "criteria": ["CSV-1.2", "CSV-1.3"],
        "after": ["T1"],
        "size": "small",
        "reason": "It changes one screen.",
    }
    row = log.rows(repo.common_dir, "feature")[-1]
    assert (row["action"], row["outcome"]) == ("split spec", "passed")


@pytest.mark.parametrize(
    ("spec", "rule", "reason"),
    [
        (CALM, "none", "Critical criterion: CSV-1.1"),
        (MAJOR.replace("not critical", "critical"), "none", "journey"),
        (MAJOR, "journey", "journey.* It changes one"),
        (MAJOR, "data", "stored data.* It changes one"),
        (MAJOR, "api", "API.* It changes one"),
    ],
)
def test_each_rule_makes_a_ticket_large_with_the_reason(repo, spec, rule, reason):
    repo.approved_spec(spec)
    ticket = split(repo, [planned("CSV-1.1", "CSV-1.2", "CSV-1.3", rule=rule)])["T1"]
    assert ticket["size"] == "large"
    assert re.search(reason, ticket["reason"])


def test_a_critical_journey_leaves_a_ticket_of_only_wording_small(repo):
    repo.approved_spec(MAJOR.replace("not critical", "critical").replace("| Minor |", "| Major |"))
    tickets = [planned("CSV-1.1"), planned("CSV-1.2"), planned("CSV-1.3")]
    sizes = [ticket["size"] for ticket in split(repo, tickets).values()]
    assert sizes == ["large", "large", "small"]


@pytest.mark.parametrize(
    ("tickets", "reason"),
    [
        ([planned("CSV-1.2", "CSV-1.3")], "CSV-1.1 is in no ticket"),
        ([*ONE, planned("CSV-1.1")], "CSV-1.1 is in more than one ticket"),
        ([*ONE, planned("CSV-1.9")], "T2: CSV-1.9 is not a criterion"),
        ([*ONE, planned()], "T2: .*no criteria"),
        ([planned("CSV-1.1", "CSV-1.2"), planned("CSV-1.3")], "CSV-1.2, CSV-1.3 .*one ticket"),
        ([planned("CSV-1.1", after=["T2"]), TWO[1]], "T1: .*T2"),
        ([planned("CSV-1.1", after=["T1"]), TWO[1]], "T1: .*T1"),
        ([planned("CSV-1.1", rule="big"), TWO[1]], "T1: .*rule"),
        ([planned("CSV-1.1", why=" "), TWO[1]], "T1: .*why"),
        ([{"title": "A"}], "format"),
        ({"T1": ONE[0]}, "format"),
    ],
)
def test_a_wrong_split_is_refused_and_changes_nothing(repo, tickets, reason):
    repo.approved_spec()
    before = state.load(repo.common_dir)
    with pytest.raises(state.StateError, match=reason):
        split(repo, tickets)
    assert state.load(repo.common_dir) == before


def test_a_retired_criterion_belongs_to_no_ticket(repo):
    repo.approved_spec(SPEC.replace("| Critical |", "| Retired |"))
    with pytest.raises(state.StateError, match=r"CSV-1\.1 is not a criterion"):
        split(repo, ONE)
    split(repo, [planned("CSV-1.2", "CSV-1.3")])


def test_a_build_cannot_be_started_twice(open_build):
    finish(open_build, "T1")
    with pytest.raises(state.StateError, match="build"):
        split(open_build, ONE)
    assert build.resume(open_build.common_dir, "feature") == ["T2"]


def test_the_command_splits_the_spec_and_shows_the_tickets_again(repo, tmp_path):
    def run(*args, tickets=""):
        result = subprocess.run(
            ["python3", "-I", "-S", str(SCRIPT), *args],
            input=tickets,
            cwd=folder,
            check=False,
            capture_output=True,
            text=True,
        )
        assert (result.returncode, result.stderr) == (0, "")
        return result.stdout

    folder = repo.worktree(tmp_path / "linked", "other")
    assert "No feature is open" in run("check", "")
    repo.approved_spec(MAJOR)
    assert str(repo.folder / "docs/specs/feature.md") in run("check", "with tickets")
    first = "title: Download: a month\ncriteria: CSV-1.1\nrule: none\nwhy: It's one screen.\n"
    assert "CSV-1.2 is in no ticket" in run("split", tickets=first)
    assert "format" in run("split", tickets="title: A\nand more")
    second = "title: Names\ncriteria: CSV-1.2, CSV-1.3\nafter: T1\nrule: none\nwhy: Wording.\n"
    shown = run("split", "feature", tickets=f"{first}\n{second}")
    assert "T1. Download: a month\n   Small: It's one screen.\n" in shown
    assert "   Criteria: CSV-1.2, CSV-1.3\n   Waits for: T1\n" in shown
    assert shown.count("Build: feature, 0 min") == 1
    assert shown.partition("\n\nNext: ")[0] in run("check", "")
    shown = run("start", "feature")
    assert re.search(
        r'T1\. .*helper.py" brief T1 feature\nT2\. Names: waits for T1', shown, re.DOTALL
    )
    assert "Not built yet: CSV-1.1, CSV-1.2, CSV-1.3" in shown


# A branch and a folder for a ticket


def test_a_ticket_gets_a_branch_and_a_folder_outside_the_project(open_build):
    folder = start(open_build, "T1")

    assert git(folder, "branch", "--show-current") == "feature-T1"
    assert open_build.folder not in folder.parents
    assert git(open_build.folder, "status", "--porcelain") == ""
    assert saved(open_build)["T1"]["status"] == "building"
    row = log.rows(open_build.common_dir, "feature")[-1]
    assert (row["action"], row["ticket"], row["outcome"]) == ("start ticket", "T1", "passed")
    assert row["seconds"] > 0


def test_a_ticket_waits_for_the_others_and_starts_from_their_work(repo):
    repo.approved_spec()
    split(repo, [TWO[0], {**TWO[1], "after": ["T1"]}])
    assert "T2. A: waits for T1." in next_steps(repo)
    assert saved(repo)["T2"]["status"] == "todo"

    work_in(start(repo, "T1"))
    repo.git("merge", "-q", "feature-T1")
    finish(repo, "T1")
    assert (start(repo, "T2") / "work").exists()


def test_starting_again_keeps_the_work_and_brings_back_a_lost_folder(open_build):
    folder = start(open_build, "T1")
    work_in(folder)
    before = saved(open_build)
    (folder / "notes").write_text("not committed")

    assert start(open_build, "T1") == folder
    assert (folder / "notes").exists()

    folder.rename(folder.with_name("moved"))
    assert (start(open_build, "T1") / "work").exists()
    assert saved(open_build) == before


@pytest.mark.parametrize("made", ["branch", "folder"])
def test_a_start_that_was_interrupted_goes_on_from_the_newest_feature(open_build, made):
    if made == "branch":
        open_build.git("branch", "feature-T1")
    else:
        start(open_build, "T1")
        with state.change(open_build.common_dir, "feature") as current:
            current["tickets"]["T1"].update(status="todo", branch=None)
    open_build.commit("newer")

    assert (start(open_build, "T1") / "newer").exists()
    assert build.resume(open_build.common_dir, "feature") == ["T1", "T2"]


def test_what_may_hold_work_is_never_replaced(open_build, tmp_path):
    work_in(open_build.worktree(tmp_path / "mine", "feature-T1"))
    tickets = tmp_path / "repo-tickets"
    (tickets / "feature-T1-2").mkdir(parents=True)
    dirty = open_build.worktree(tickets / "feature-T1-3", "feature-T1-3")
    (dirty / "notes").write_text("mine")
    unfinished = open_build.worktree(tickets / "feature-T1-4", "feature-T1-4")
    open_build.git("worktree", "lock", "--reason", "initializing", str(unfinished))

    assert start(open_build, "T1") == tickets / "feature-T1-5"
    assert (tmp_path / "mine/work").exists()
    assert (dirty / "notes").exists()


# The packages in the folder of a ticket


@pytest.fixture
def web(repo, tmp_path, monkeypatch):
    """A split project, with stand-ins for the package managers that note their folder."""
    programs = Programs(tmp_path / "bin")
    monkeypatch.setenv("PATH", f"{programs.bin}{os.pathsep}{os.environ['PATH']}")
    for name in ("npm", "pnpm", "uv"):
        programs.program(name, 'echo "$PWD" >> "$0.calls"')
    repo.commit("package-lock.json")
    repo.approved_spec()
    split(repo, TWO)
    programs.repo = repo
    return programs


def test_each_part_gets_the_packages_of_its_lock_file_once(web):
    parts = [{"root": root} for root in ("web", "packages/a", "packages/b", "api")]
    for name, text in {
        "web/pnpm-lock.yaml": "",
        "api/uv.lock": "",
        ".cook/stack.lock.json": json.dumps({"parts": parts}),
    }.items():
        path = web.repo.folder / name
        path.parent.mkdir()
        path.write_text(text)
    web.repo.git("add", ".")
    web.repo.git("commit", "-q", "-m", "parts")

    folder = start(web.repo, "T1")
    start(web.repo, "T1")

    npm, npm_folder = web.calls("npm")
    assert npm.startswith("ci ")
    assert npm_folder == str(folder)
    pnpm, pnpm_folder = web.calls("pnpm")
    assert "--frozen-lockfile" in pnpm
    assert pnpm_folder == str(folder / "web")
    assert web.calls("uv") == ["sync --locked", str(folder / "api")]
    rows = log.rows(web.repo.common_dir, "feature")
    assert [row["action"] for row in rows[-4:-1]] == ["install packages"] * 3


def test_a_failed_install_is_explained_and_the_next_try_works(web):
    web.program("npm", 'echo "no internet" >&2; exit 1')
    with pytest.raises(state.StateError, match=r"(?s)T1.*npm ci.*no internet"):
        start(web.repo, "T1")
    assert saved(web.repo)["T1"]["status"] == "todo"
    row = log.rows(web.repo.common_dir, "feature")[-2]
    assert (row["action"], row["ticket"], row["outcome"]) == ("install packages", "T1", "failed")

    web.program("npm")
    assert start(web.repo, "T1").exists()
    assert len(web.calls("npm")) == 2


# Picking up again


def test_resume_skips_finished_tickets_and_keeps_the_rest(open_build):
    start(open_build, "T1")
    finish(open_build, "T1")
    work_in(start(open_build, "T2"))
    assert build.resume(open_build.common_dir, "feature") == ["T2"]


@pytest.mark.parametrize("how", ["--ff-only", "--no-ff"])
def test_a_ticket_merged_by_hand_counts_as_done(open_build, how):
    work_in(start(open_build, "T1"))
    open_build.git("merge", "-q", how, "feature-T1")

    assert build.resume(open_build.common_dir, "feature") == ["T2"]
    assert saved(open_build)["T1"]["status"] == "done"


def test_a_branch_without_commits_is_not_done_when_the_feature_moves_on(open_build):
    start(open_build, "T1")
    open_build.commit("other-work")
    assert build.resume(open_build.common_dir, "feature") == ["T1", "T2"]


def test_a_deleted_branch_is_reported_and_can_start_again(open_build):
    folder = start(open_build, "T1")
    open_build.git("worktree", "remove", str(folder))
    open_build.git("branch", "-D", "feature-T1")

    assert re.search(
        "T1.*stopped.*feature-T1 is gone.*/buildmax:retry T1", next_steps(open_build), re.DOTALL
    )
    decide.retry(open_build.common_dir, "feature", "T1", "")
    assert "T1. A: start the agent `buildmax:helper`" in next_steps(open_build)
    assert folder.exists()


# What comes next


def test_all_that_can_start_is_started_and_one_that_cannot_stops_no_other(web):
    web.program("npm", 'case "$PWD" in *T2) echo no internet; exit 1;; esac')
    shown = next_steps(web.repo)
    assert "T1. A: start the agent `buildmax:helper`" in shown
    assert re.search("T2. A: could not start.*no internet", shown, re.DOTALL)
    assert (saved(web.repo)["T1"]["status"], saved(web.repo)["T2"]["status"]) == (
        "building",
        "todo",
    )

    finish(web.repo, "T1")
    web.program("npm")
    shown = next_steps(web.repo)
    assert "T1." not in shown
    assert "Built: CSV-1.1\nNot built yet: CSV-1.2, CSV-1.3" in shown
    finish(web.repo, "T2")
    assert "buildmax:reviewer" in next_steps(web.repo)


# Tickets on or off


@pytest.mark.parametrize(
    ("git_config", "said", "on"),
    [
        ([], "", False),
        ([], "feature with tickets", True),
        (["on"], "", True),
        (["on"], "no tickets", False),
        (["off"], "with tickets", True),
    ],
)
def test_tickets_are_off_unless_the_user_turns_them_on(repo, git_config, said, on):
    repo.approved_spec()
    for value in git_config:
        repo.git("config", "buildmax.tickets", value)
    shown = subprocess.run(
        ["python3", str(SCRIPT), "check", said],
        cwd=repo.folder,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert ('build.py" split feature <<' in shown) is on
    assert ("as few helpers" in shown) is not on
    assert [ticket["branch"] for ticket in saved(repo).values()] == ([] if on else ["feature"])


def test_an_open_build_goes_on_as_it_was_started(open_build, monkeypatch, capsys):
    monkeypatch.chdir(open_build.folder)
    build.main("check", "")
    assert "T2. A\n   Large" in capsys.readouterr().out
    assert set(saved(open_build)) == {"T1", "T2"}


def test_a_build_without_tickets_follows_the_spec_when_it_changes(repo):
    repo.approved_spec()
    split(repo, None)
    shown = next_steps(repo)
    assert "one after the other" in shown
    assert "never read code just for this" in shown
    assert not (repo.folder.parent / "repo-tickets").exists()
    repo.commit("work")
    finish(repo, "T1", ["CSV-1.1"])
    assert "Not built yet: CSV-1.2, CSV-1.3" in next_steps(repo)
    finish(repo, "T1", ["CSV-1.2", "CSV-1.3"])
    shown = next_steps(repo)
    assert "Not built yet" not in shown
    assert "never read code" not in shown  # No helper starts now.

    row = "| CSV-1.4 | Minor | THE app SHALL sort. | unit |\n"
    repo.write_spec(
        SPEC.replace("\n## Out of", row + "\n## Out of", 1).replace("|\n\n| C", "|\n| C")
    )
    approve.approve(repo.common_dir, "feature")
    assert "at its end only the IDs that it builds" in next_steps(repo)
    assert saved(repo)["T1"]["criteria"] == ["CSV-1.4"]


def test_a_ticket_that_stopped_on_the_spec_goes_on_once_the_change_is_approved(repo):
    repo.approved_spec()
    split(repo, None)
    with state.change(repo.common_dir, "feature") as current:
        current["tickets"]["T1"].update(stopped="Two criteria clash.", tries=2, begun=["CSV-1.1"])
    repo.write_spec(SPEC.replace("every payment", "each payment"))
    assert "stopped" in next_steps(repo)

    approve.approve(repo.common_dir, "feature")

    assert "buildmax:helper" in next_steps(repo)
    assert saved(repo)["T1"]["tries"] == 0


def test_tickets_off_waits_for_the_users_own_files(repo):
    repo.approved_spec()
    (repo.folder / "notes").write_text("mine")
    with pytest.raises(state.StateError, match="notes"):
        split(repo, None)
    assert state.load(repo.common_dir)["feature"]["step"] == "spec"


# One call at a time, and its progress

HOLD = """
import sys, time
from buildmax import build, state
with build.alone(sys.argv[1], "feature"):
    print("holds", flush=True)
    try:
        sys.stdin.readline()
        with state.change(sys.argv[1], "feature") as current:
            build.finish_ticket(current, "T1")
    finally:
        print("cleaned", flush=True)
"""


@pytest.fixture
def held(open_build, monkeypatch):
    """Another call that works on the feature, until it gets a line. Then it finishes T1."""
    monkeypatch.chdir(open_build.folder)
    pipes = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "text": True}
    process = subprocess.Popen([sys.executable, "-c", HOLD, open_build.common_dir], **pipes)
    assert process.stdout.readline() == "holds\n"
    yield process
    process.kill()
    process.communicate()


def test_a_second_call_waits_and_goes_on_from_the_new_state(open_build, held, capsys):
    command = [sys.executable, str(SCRIPT), "start", "feature"]
    second = subprocess.Popen(command, stdout=subprocess.PIPE, text=True)
    with pytest.raises(subprocess.TimeoutExpired):
        second.wait(0.4)
    build.main("check")  # What the user types does not wait.
    assert "works on feature already" in capsys.readouterr().out
    held.communicate("go\n")
    shown = second.communicate(timeout=20)[0]
    assert "Built: CSV-1.1" in shown
    assert "brief T1" not in shown
    assert "brief T2 feature" in shown


def test_cancel_stops_a_call_at_once_and_a_waiting_one_begins_nothing(open_build, held, capsys):
    decide.main("cancel", "")
    assert held.communicate(timeout=5)[0] == "cleaned\n"
    assert saved(open_build) == {}  # It did not go on.
    with pytest.raises(state.StateError, match="not being built now"):
        build.main("start", "feature")
    decide.main("cancel", "")
    assert "nothing to cancel" in capsys.readouterr().out


def test_cancel_of_one_ticket_leaves_the_call_alone(open_build, held):
    decide.main("cancel", "T2")
    assert held.poll() is None
    assert "stopped" in saved(open_build)["T2"]


def test_a_build_shows_a_block_at_its_start_and_when_it_waits(repo, monkeypatch, capsys):
    def run(*args):
        build.main(*args)
        return capsys.readouterr().out

    repo.approved_spec()
    monkeypatch.chdir(repo.folder)
    shown = run("check", "")
    assert shown.index("end your turn with this") < shown.index("  0%\nBuild: feature, 0 min")
    assert shown.index("  0%\nBuild") < shown.index("progress.py")
    assert shown.index("progress.py") < shown.index("buildmax:helper")
    assert "%" not in run("start", "feature")
    decide.main("cancel", "T1")
    assert "min\n" not in capsys.readouterr().out
    shown = run("start", "feature")
    assert "Now: buildmax waits for your decision about T1." in shown
    assert "progress.py" not in shown
    decide.main("retry", "T1")
    shown = capsys.readouterr().out
    assert shown.index("Next: ") < shown.index("progress.py") < shown.index("`run_in_background`")

    monkeypatch.setattr(build, "next_steps", lambda *_: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        build.main("start", "feature")
    assert "buildmax waits for your help" in capsys.readouterr().out


def test_a_build_goes_on_without_its_progress(repo, monkeypatch, capsys):
    repo.approved_spec()
    monkeypatch.chdir(repo.folder)
    monkeypatch.setattr(progress, "change", lambda *_: 1 / 0)
    build.main("check")
    decide.main("cancel", "T1")
    build.main("start", "feature")
    decide.main("retry", "T1")
    build.main("start", "feature")
    shown = capsys.readouterr().out
    assert "%" not in shown
    assert shown.count("as few helpers") == 2
    assert "/buildmax:retry T1" in shown
