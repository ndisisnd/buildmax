import subprocess
import sys
from pathlib import Path

from buildmax import log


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
