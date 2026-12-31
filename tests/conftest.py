import shutil
import subprocess
from pathlib import Path

import pytest

from buildmax import approve, state

SPEC = """\
# Download as CSV

Prefix: CSV

## Objective

For: a bookkeeper who moves the month into another program
North star: They have all payments of a month in one file.
Success signal: The downloaded file opens, with one line for each payment.
Journey: critical

## Requirements

### CSV-1 Download a month
As a bookkeeper, I want to download a month, so that I can use it elsewhere.

| ID | Severity | Criterion | Test |
|---|---|---|---|
| CSV-1.1 | Critical | WHEN the user downloads a month THE app SHALL give every payment. | integration |
| CSV-1.2 | Minor | IF a name has a \\| in it THEN THE app SHALL keep it. | unit |
| CSV-1.3 | Trivial | THE app SHALL call the button "Download". | none |

## Out of scope

- Other file types.

## Open questions

- Q1 Which month comes first?
  Assumed: this month.
"""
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

    def write_spec(self, text=SPEC):
        path = self.folder / "docs/specs/feature.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def approved_spec(self, text=SPEC):
        """Open the feature of this branch, with a spec that is approved and committed."""
        state.create(self.common_dir, "feature")
        self.write_spec(text)
        approve.approve(self.common_dir, "feature")
        self.git("add", "docs")
        self.git("commit", "-q", "-m", "spec")

    def worktree(self, folder, branch):
        self.git("worktree", "add", "-q", "-b", branch, str(folder))
        return folder


@pytest.fixture
def repo(tmp_path):
    return Repo(Path(tmp_path).resolve() / "repo")
