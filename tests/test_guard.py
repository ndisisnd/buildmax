import pytest

from buildmax import state
from buildmax.guard import refusal


def open_feature(repo, step, feature="feature"):
    state.create(repo.common_dir, feature)
    with state.change(repo.common_dir, feature) as current:
        current["step"] = step


@pytest.fixture
def building(repo):
    open_feature(repo, "build")
    return repo


@pytest.mark.parametrize("name", ["app.py", "tests/new/test_app.py", ".git/buildmax/state.json"])
def test_main_thread_is_refused_and_helper_is_not(building, name):
    path = building.folder / name
    assert "helper" in refusal(path, by_helper=False)
    assert refusal(path, by_helper=True) is None


@pytest.mark.parametrize("step", ["spec", "ship"])
def test_guard_is_off_outside_the_build_step(repo, step):
    open_feature(repo, step)
    assert refusal(repo.folder / "app.py", by_helper=False) is None


def test_refusal_names_every_feature_that_is_building_and_no_other(building):
    open_feature(building, "build", "fix-label")
    open_feature(building, "spec", "search")
    reason = refusal(building.folder / "app.py", by_helper=False)
    assert "feature, fix-label" in reason
    assert "search" not in reason


def test_repo_without_buildmax_is_left_alone(repo):
    assert refusal(repo.folder / "app.py", by_helper=False) is None


def test_documents_and_files_outside_the_project_are_left_alone(building, tmp_path):
    assert refusal(building.folder / "docs" / "README.md", by_helper=False) is None
    assert refusal(tmp_path / "app.py", by_helper=False) is None


def test_other_worktrees_are_guarded(building, tmp_path):
    worktree = building.worktree(tmp_path / "elsewhere", "ticket")
    assert refusal(worktree / "app.py", by_helper=False)


def test_a_repo_nested_in_the_project_is_guarded(building):
    building.git("init", "-q", "vendor")
    assert refusal(building.folder / "vendor" / "lib.py", by_helper=False)


def test_symlinks_do_not_get_around_the_guard(building, tmp_path):
    (tmp_path / "link").symlink_to(building.folder)
    (tmp_path / "notes.md").symlink_to(building.folder / "app.py")
    assert refusal(tmp_path / "link" / "app.py", by_helper=False)
    assert refusal(tmp_path / "notes.md", by_helper=False)
