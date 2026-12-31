import json
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from buildmax import state

HEALTHY = {"feature": "feature", "step": "build", "tickets": {"T1": {"status": "todo"}}}


def write_raw(repo, text):
    path = Path(repo.common_dir, "buildmax", "state.json")
    path.parent.mkdir()
    path.write_text(text)
    return path


def test_every_worktree_shares_one_uncommitted_state(repo, tmp_path):
    worktree = repo.worktree(tmp_path / "elsewhere", "ticket")
    state.create(next(state.common_dirs(worktree)), "feature")

    assert state.load(next(state.common_dirs(repo.folder)))["feature"] == "feature"
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo.folder,
        check=True,
        capture_output=True,
        text=True,
    )
    assert status.stdout == ""


def test_a_second_feature_does_not_replace_the_first(repo):
    state.create(repo.common_dir, "feature")
    with pytest.raises(state.StateError, match="feature"):
        state.create(repo.common_dir, "other")
    assert state.load(repo.common_dir)["feature"] == "feature"


@pytest.mark.parametrize(
    "text",
    [
        "",
        '{"feature": "feature", "st',
        "[]",
        json.dumps({**HEALTHY, "step": "biuld"}),
        json.dumps({**HEALTHY, "tickets": {"T1": {"status": "building"}}}),
    ],
)
def test_damaged_state_is_reported_and_kept(repo, text):
    path = write_raw(repo, text)
    with pytest.raises(state.StateError, match="state.json"):
        state.load(repo.common_dir)
    with pytest.raises(state.StateError), state.change(repo.common_dir):
        pass
    with pytest.raises(state.StateError):
        state.create(repo.common_dir, "feature")
    assert path.read_text() == text


def test_an_invalid_change_is_not_saved(repo):
    write_raw(repo, json.dumps(HEALTHY))
    with pytest.raises(state.StateError), state.change(repo.common_dir) as current:
        current["step"] = "deploy"
    assert state.load(repo.common_dir) == HEALTHY


def test_processes_that_write_at_once_lose_nothing(repo):
    write_raw(repo, json.dumps(HEALTHY))
    code = """
import sys
from buildmax import state
for n in range(20):
    with state.change(sys.argv[1]) as current:
        current["tickets"][f"{sys.argv[2]}-{n}"] = {"status": "todo"}
"""
    writers = [
        subprocess.Popen([sys.executable, "-c", code, repo.common_dir, str(w)]) for w in range(4)
    ]
    assert [w.wait() for w in writers] == [0] * 4
    assert len(state.load(repo.common_dir)["tickets"]) == 1 + 4 * 20


def test_a_process_killed_while_writing_leaves_the_last_state(repo):
    write_raw(repo, json.dumps(HEALTHY))
    code = """
import os, signal, sys
from buildmax import state
os.fsync = lambda _: os.kill(os.getpid(), signal.SIGKILL)
with state.change(sys.argv[1]) as current:
    current["step"] = "ship"
"""
    killed = subprocess.run([sys.executable, "-c", code, repo.common_dir], check=False)
    assert killed.returncode == -signal.SIGKILL
    assert state.load(repo.common_dir) == HEALTHY
    with state.change(repo.common_dir) as current:
        current["step"] = "ship"
    assert state.load(repo.common_dir)["step"] == "ship"
