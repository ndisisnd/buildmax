from pathlib import Path

import pytest

from buildmax import log, results


class Check:
    """A check that counts its runs, on a repo where it depends on `first` and `gone`."""

    def __init__(self, repo):
        self.repo = repo
        self.runs = 0
        self.outcome = "passed"
        self.during = lambda: None

    def __call__(self):
        self.runs += 1
        self.during()
        return self.outcome, "2 tests"

    def run(self, **changes):
        inputs = {
            "worktree": self.repo.folder,
            "files": ["first", "gone"],
            "settings": ["pytest", "-q"],
            "tool_version": "8.0",
            **changes,
        }
        name = inputs.pop("name", "unit tests")
        return results.run_check(self.repo.common_dir, "feature", name, self, **inputs)

    def outcomes(self):
        return [row["outcome"] for row in log.rows(self.repo.common_dir, "feature")]


@pytest.fixture
def check(repo):
    return Check(repo)


@pytest.fixture
def clock(monkeypatch):
    """The time in seconds, which moves only when a test moves it."""
    now = [1_000_000.0]
    monkeypatch.setattr(results.time, "time", lambda: now[0])
    monkeypatch.setattr(results.time, "monotonic", lambda: now[0])
    return now


def test_a_second_run_on_the_same_input_is_reused(check, clock):
    def take_a_while():
        clock[0] += 12.5

    check.during = take_a_while
    check.run(ticket="T1")
    check.run(ticket="T2")

    assert check.runs == 1
    first, second = log.rows(check.repo.common_dir, "feature")
    assert (first["ticket"], first["outcome"], first["seconds"]) == ("T1", "passed", 12.5)
    assert first["detail"] == "2 tests"
    assert (second["ticket"], second["outcome"], second["seconds"]) == ("T2", "reused", 0)
    assert second["saved_seconds"] == 12.5


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "integration tests"},
        {"settings": ["pytest", "-x"]},
        {"tool_version": "8.1"},
        {"files": ["first"]},
    ],
    ids=lambda changes: next(iter(changes)),
)
def test_a_changed_input_runs_again(check, changes):
    check.run()
    check.run(**changes)
    assert check.runs == 2


def test_changed_added_and_deleted_files_run_again(check):
    check.run()
    (check.repo.folder / "first").write_text("changed")
    check.run()
    (check.repo.folder / "gone").write_text("")
    check.run()
    (check.repo.folder / "first").unlink()
    check.run()
    assert check.runs == 4


def test_a_result_is_reused_in_another_worktree(check, tmp_path):
    ticket = check.repo.worktree(tmp_path / "ticket", "ticket")
    check.run(worktree=ticket, files=[ticket / "first"])
    check.run(files=["./first"])
    assert check.outcomes() == ["passed", "reused"]


@pytest.mark.parametrize("outcome", ["failed", "flaky", "warning"])
def test_only_a_clean_pass_is_reused(check, outcome):
    check.outcome = outcome
    check.run()
    check.run()
    assert check.outcomes() == [outcome, outcome]


def test_a_check_marked_as_not_reusable_always_runs(check):
    check.run(reusable=False)
    check.run(reusable=False)
    assert check.outcomes() == ["passed", "passed"]


def test_a_result_runs_again_from_its_maximum_age_on(check, clock):
    check.run(max_age=100)
    clock[0] += 99
    check.run(max_age=100)
    clock[0] += 1
    check.run(max_age=100)
    clock[0] -= 50  # The clock was set back, so the age is not known.
    check.run(max_age=100)
    assert check.outcomes() == ["passed", "reused", "passed", "passed"]


def test_an_input_that_changes_during_the_check_is_not_saved(check):
    first = check.repo.folder / "first"
    check.during = lambda: first.write_text("changed")
    check.run()
    first.write_text("first")
    check.during = lambda: None
    check.run()
    check.run()
    assert check.outcomes() == ["passed", "passed", "reused"]


def test_an_input_that_cannot_be_read_is_never_reused(check):
    (check.repo.folder / "gone").mkdir()
    check.run()
    check.run()
    assert check.outcomes() == ["passed", "passed"]


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"time": "x", "seconds": 1}'])
def test_an_unreadable_result_runs_the_check(check, text):
    check.run()
    [saved] = Path(check.repo.common_dir, "buildmax", "results").iterdir()
    saved.write_text(text)
    check.run()
    check.run()
    assert check.outcomes() == ["passed", "passed", "reused"]


def test_an_error_is_logged_as_failed_and_passed_on(check):
    def crash():
        raise OSError("no internet")

    check.during = crash
    with pytest.raises(OSError, match="no internet"):
        check.run()
    [row] = log.rows(check.repo.common_dir, "feature")
    assert (row["outcome"], row["detail"]) == ("failed", "OSError: no internet")
