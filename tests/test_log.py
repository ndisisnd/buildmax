import json
import re
import subprocess
import sys
from pathlib import Path

from buildmax import log, state


def test_a_row_tells_the_whole_story(repo):
    log.add(repo.common_dir, "feature", "merge", "passed", "2 commits", ticket="T1", seconds=1.5)

    [row] = log.rows(repo.common_dir, "feature")
    assert row.pop("time").endswith("+00:00")
    assert row == {
        "feature": "feature",
        "ticket": "T1",
        "action": "merge",
        "outcome": "passed",
        "detail": "2 commits",
        "seconds": 1.5,
    }


def test_branches_never_share_a_log(repo):
    # The last ones differ only by case, which a Mac does not see in file names.
    branches = ["a/b", "a-b", "a%2Fb", "x" * 240 + "1", "x" * 240 + "2", "login", "Login"]
    for branch in branches:
        log.add(repo.common_dir, branch, "build", "passed")
    for branch in branches:
        assert [row["feature"] for row in log.rows(repo.common_dir, branch)] == [branch]


def test_a_half_written_row_harms_no_other_row(repo):
    log.add(repo.common_dir, "feature", "first", "passed")
    [path] = Path(repo.common_dir, "buildmax", "log").iterdir()
    with path.open("a") as file:
        file.write('{"time": "2026-12-31T10:')
    before = path.read_bytes()
    assert [row["action"] for row in log.rows(repo.common_dir, "feature")] == ["first"]

    log.add(repo.common_dir, "feature", "second", "passed")

    assert [row["action"] for row in log.rows(repo.common_dir, "feature")] == ["first", "second"]
    assert path.read_bytes().startswith(before)


def test_processes_that_log_at_once_lose_nothing(repo):
    code = """
import sys
from buildmax import log
for n in range(20):
    log.add(sys.argv[1], "feature", f"{sys.argv[2]}-{n}", "passed", "x" * 50_000)
"""
    writers = [
        subprocess.Popen([sys.executable, "-c", code, repo.common_dir, str(w)]) for w in range(4)
    ]
    assert [w.wait() for w in writers] == [0] * 4
    actions = [row["action"] for row in log.rows(repo.common_dir, "feature")]
    assert sorted(actions) == sorted(f"{w}-{n}" for w in range(4) for n in range(20))


SCRIPTS = Path(__file__).parents[1] / "src/buildmax"


def test_a_crash_is_logged_and_told_in_one_plain_sentence(repo):
    state.create(repo.common_dir, "feature", approved=5)
    calls = (
        ("build.py", 0, ("start", "feature")),
        ("helper.py", 1, ("brief", "T1", "feature")),
        ("decide.py", 0, ("cancel", "REV-1.1 it can stay")),
    )
    broken = {"T1": {"status": "building", "branch": "feature", "base": "x"}}
    with state.change(repo.common_dir, "feature") as current:
        current.update(step="build", tickets=broken, review=5)
    for script, code, args in calls:
        command = [sys.executable, "-I", "-S", SCRIPTS / script, *args]
        done = subprocess.run(command, cwd=repo.folder, check=False, capture_output=True, text=True)
        assert (done.returncode, done.stderr) == (code, ""), script
        assert re.fullmatch(
            r"buildmax itself has a fault here, not your project: \w+Error: .+ \(\w+\.py, line \d+\)\. "
            r"Tell the user this\. Running the same command again is safe\. Then stop\.\n",
            done.stdout,
        )
        row = log.rows(repo.common_dir, "feature")[-1]
        assert (row["action"], row["outcome"]) == ("crash", "failed")
        assert row["detail"].startswith(script)
    # Also of the block of build.py, which fails for the same reason.
    assert len(log.rows(repo.common_dir, "feature")) == len(calls) + 1


def test_every_script_that_people_and_agents_run_tells_of_a_crash():
    for name in ("approve", "build", "decide", "helper", "review", "setup_repo", "small", "spec"):
        assert "    crash.run(main" in (SCRIPTS / f"{name}.py").read_text(), name


def test_a_crash_while_results_are_taken_reaches_the_user(repo):
    state.create(repo.common_dir, "feature", preview=5)
    given = json.dumps({"prompt": "/buildmax:accept all passed", "cwd": str(repo.folder)})
    command = [sys.executable, "-I", "-S", SCRIPTS / "accept.py"]
    done = subprocess.run(command, input=given, check=True, capture_output=True, text=True)
    assert done.stdout.startswith("buildmax: buildmax itself has a fault here")
    assert log.rows(repo.common_dir, "feature")[-1]["action"] == "crash"
