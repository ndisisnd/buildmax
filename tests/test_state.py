import json
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from buildmax import state

BUILDING = {"step": "build", "tickets": {"T1": {"status": "todo"}}}
HEALTHY = {"feature": BUILDING, "fix": {"step": "spec", "tickets": {}}}


def write_raw(repo, text):
    path = Path(repo.common_dir, "buildmax", "state.json")
    path.parent.mkdir()
    path.write_text(text)
    return path


def test_every_worktree_shares_one_uncommitted_state(repo, tmp_path):
    worktree = repo.worktree(tmp_path / "elsewhere", "ticket")
    state.create(next(state.common_dirs(worktree)), "feature")

    assert list(state.load(next(state.common_dirs(repo.folder)))) == ["feature"]
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo.folder,
        check=True,
        capture_output=True,
        text=True,
    )
    assert status.stdout == ""


def test_opening_a_feature_keeps_the_others_and_refuses_an_open_one(repo):
    write_raw(repo, json.dumps(HEALTHY))
    state.create(repo.common_dir, "search")
    with pytest.raises(state.StateError, match="feature is already open"):
        state.create(repo.common_dir, "feature")
    assert state.load(repo.common_dir) == {**HEALTHY, "search": {"step": "spec", "tickets": {}}}


def test_a_feature_that_is_not_open_cannot_be_changed(repo):
    write_raw(repo, json.dumps(HEALTHY))
    with pytest.raises(state.StateError, match="search"), state.change(repo.common_dir, "search"):
        pass
    assert state.load(repo.common_dir) == HEALTHY


@pytest.mark.parametrize(
    "text",
    [
        "",
        '{"feature": {"st',
        "[]",
        json.dumps({**HEALTHY, "fix": {"step": "biuld", "tickets": {}}}),
        json.dumps({"feature": {**BUILDING, "tickets": {"T1": {"status": "building"}}}}),
    ],
)
def test_damaged_state_is_reported_and_kept(repo, text):
    path = write_raw(repo, text)
    with pytest.raises(state.StateError, match=r"state\.json"):
        state.load(repo.common_dir)
    with pytest.raises(state.StateError), state.change(repo.common_dir, "feature"):
        pass
    with pytest.raises(state.StateError):
        state.create(repo.common_dir, "search")
    assert path.read_text() == text


def test_an_invalid_change_is_not_saved(repo):
    write_raw(repo, json.dumps(HEALTHY))
    with pytest.raises(state.StateError), state.change(repo.common_dir, "feature") as current:
        current["step"] = "deploy"
    assert state.load(repo.common_dir) == HEALTHY


def test_processes_that_write_at_once_lose_nothing(repo):
    write_raw(repo, json.dumps(HEALTHY))
    code = """
import sys
from buildmax import state
for n in range(20):
    with state.change(sys.argv[1], sys.argv[2]) as current:
        current["tickets"][f"{sys.argv[3]}-{n}"] = {"status": "todo"}
"""
    writers = [
        subprocess.Popen([sys.executable, "-c", code, repo.common_dir, feature, writer])
        for feature in HEALTHY
        for writer in "ab"
    ]
    assert [w.wait() for w in writers] == [0] * 4
    saved = state.load(repo.common_dir)
    assert [len(saved[feature]["tickets"]) for feature in HEALTHY] == [1 + 40, 40]


def test_a_process_killed_while_writing_leaves_the_last_state(repo):
    write_raw(repo, json.dumps(HEALTHY))
    code = """
import os, signal, sys
from buildmax import state
os.fsync = lambda _: os.kill(os.getpid(), signal.SIGKILL)
with state.change(sys.argv[1], "feature") as current:
    current["step"] = "ship"
"""
    killed = subprocess.run([sys.executable, "-c", code, repo.common_dir], check=False)
    assert killed.returncode == -signal.SIGKILL
    assert state.load(repo.common_dir) == HEALTHY
    with state.change(repo.common_dir, "feature") as current:
        current["step"] = "ship"
    assert state.load(repo.common_dir)["feature"]["step"] == "ship"
