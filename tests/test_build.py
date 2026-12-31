import pytest

from buildmax import build, state


@pytest.fixture
def open_build(repo):
    state.create(repo.common_dir, "feature")
    build.start_build(repo.common_dir, "feature", ["T1", "T2"])
    return repo


def start(repo, ticket_id, branch):
    repo.git("branch", branch)
    build.start_ticket(repo.common_dir, "feature", ticket_id, branch)


def work_on(repo, branch):
    repo.git("switch", "-q", branch)
    repo.commit(f"work-{branch}")
    repo.git("switch", "-q", "feature")


def test_resume_skips_finished_tickets_and_keeps_the_rest(open_build):
    start(open_build, "T1", "one")
    build.finish_ticket(open_build.common_dir, "feature", "T1")
    start(open_build, "T2", "two")
    work_on(open_build, "two")

    assert build.resume(open_build.common_dir, "feature") == ["T2"]
    assert state.load(open_build.common_dir)["feature"]["tickets"]["T2"]["branch"] == "two"


@pytest.mark.parametrize("how", ["--ff-only", "--no-ff"])
def test_a_ticket_merged_by_hand_counts_as_done(open_build, how):
    start(open_build, "T1", "one")
    work_on(open_build, "one")
    open_build.git("merge", "-q", how, "one")

    assert build.resume(open_build.common_dir, "feature") == ["T2"]
    assert state.load(open_build.common_dir)["feature"]["tickets"]["T1"]["status"] == "done"


def test_a_branch_without_commits_is_not_done_when_the_feature_moves_on(open_build):
    start(open_build, "T1", "one")
    open_build.commit("other-work")

    assert build.resume(open_build.common_dir, "feature") == ["T1", "T2"]


def test_a_deleted_branch_is_reported_and_not_guessed(open_build):
    start(open_build, "T1", "one")
    open_build.git("branch", "-D", "one")

    with pytest.raises(state.StateError, match=r"T1.*one"):
        build.resume(open_build.common_dir, "feature")


def test_a_finished_ticket_cannot_start_again(open_build):
    build.finish_ticket(open_build.common_dir, "feature", "T1")
    with pytest.raises(state.StateError, match="T1"):
        start(open_build, "T1", "one")


def test_a_build_cannot_be_started_twice(open_build):
    build.finish_ticket(open_build.common_dir, "feature", "T1")
    with pytest.raises(state.StateError, match="build"):
        build.start_build(open_build.common_dir, "feature", ["T1"])
    assert build.resume(open_build.common_dir, "feature") == ["T2"]
