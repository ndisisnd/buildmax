import subprocess
from pathlib import Path

import pytest


class Repo:
    """A real git repo on a feature branch, in a temporary folder."""

    def __init__(self, folder):
        self.folder = folder
        self.common_dir = str(folder / ".git")
        folder.mkdir()
        self.git("init", "-q", "-b", "feature")
        self.commit("first")

    def git(self, *args):
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(["git", *identity, *args], cwd=self.folder, check=True, capture_output=True)

    def commit(self, name):
        (self.folder / name).write_text(name)
        self.git("add", name)
        self.git("commit", "-q", "-m", name)

    def worktree(self, folder, branch):
        self.git("worktree", "add", "-q", "-b", branch, str(folder))
        return folder


@pytest.fixture
def repo(tmp_path):
    return Repo(Path(tmp_path).resolve() / "repo")
