import shutil
import subprocess
from pathlib import Path

import pytest

STAND_IN = Path(__file__).with_name("stand_in.sh")


class Programs:
    """A folder for the PATH, with stand-ins that note how they were called."""

    def __init__(self, folder):
        self.bin = folder
        folder.mkdir()

    def program(self, name, script="", folder=None):
        """Add a program that runs `script`, or change what it does."""
        path = (folder or self.bin) / name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(STAND_IN)
        path.with_name(f"{name}.script").write_text(script)

    def real_program(self, name):
        (self.bin / name).symlink_to(shutil.which(name))

    def calls(self, name):
        path = self.bin / f"{name}.calls"
        return path.read_text().splitlines() if path.exists() else []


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
