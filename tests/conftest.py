import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from buildmax import approve, build, helper, log, run_tests, state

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
FILES = {
    ".gitignore": "__pycache__\n.pytest_cache\n",
    "pytest.ini": "[pytest]\npythonpath = .\n",
    "pyproject.toml": 'name = "shop"\ndependencies = [\n    "httpx>=0.27",\n]\n',
    ".cook/stack.lock.json": '{"parts": [{"root": ".", "stack": "python", "commands": '
    '{"test": "uv run pytest", "lintFile": "lint {file}", "typecheck": "types"}}]}',
}
SMALL = SPEC.replace("Journey: critical", "Journey: not critical").replace("Critical", "Major")
ALL = ("CSV-1.1", "CSV-1.2", "CSV-1.3")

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
        command = ["git", *identity, *args]
        done = subprocess.run(command, cwd=self.folder, check=True, capture_output=True, text=True)
        return done.stdout.strip()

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


def planned(*criteria, after=()):
    after = list(after)
    return {"title": "A", "criteria": criteria, "after": after, "rule": "none", "why": "Small."}


ONE = [planned(*ALL)]


class Build:
    def __init__(self, repo, programs, tickets):
        self.repo, self.programs = repo, programs
        self.where = (repo.common_dir, "feature")
        build.start_build(*self.where, tickets)
        build.next_steps(*self.where)

    def ticket(self, id="T1"):
        return state.load(self.repo.common_dir)["feature"]["tickets"][id]

    def write(self, files, id="T1"):
        folder = build.ticket_folder(self.repo.common_dir, self.ticket(id)["branch"])
        for name, text in files.items():
            with open(os.path.join(folder, name), "w") as file:
                file.write(text)

    def work(self, id="T1", *names):
        return helper.Work(*self.where, id, names)

    def red(self, id="T1", *names, why=""):
        return helper.red(self.work(id, *names), why)

    def finish(self, id="T1", *names, message="✨ feat: lines"):
        return helper.finish(self.work(id, *names), message)

    def rows(self, action):
        return [row for row in log.rows(*self.where) if row["action"] == action]


def run_quickly(suite, again=(), only=()):
    """Stand in for `Suite.run`: run the tests here, because each start of pytest takes time."""
    folder, found = Path(suite.folder), {}
    paths = [folder / file for file in suite.files or () if file.startswith("test_")]
    for path in paths if suite.files is not None else folder.glob("test_*.py"):
        script = f"import sys; sys.path[0:0] = [{str(folder)!r}]\n{path.read_text()}"
        before = set(sys.modules)
        try:
            space = {}
            exec(script, space)  # noqa: S102
            tests = {name: test for name, test in space.items() if name.startswith("test_")}
        except (ImportError, SyntaxError) as error:
            found[path.stem, "loading"] = f"E   {type(error).__name__}: {error}"
            tests = {}
        for name, test in tests.items():
            try:
                found[path.stem, name] = test()
            except AssertionError:  # noqa: PERF203
                found[path.stem, name] = "E   assert"
        for name in set(sys.modules) - before:
            del sys.modules[name]
    return int(any(found.values())), found, ""


@pytest.fixture
def opened(repo, tmp_path, monkeypatch, request):
    """Return a function that starts a build with these tickets."""
    for name in ("GIT_AUTHOR", "GIT_COMMITTER"):
        monkeypatch.setenv(f"{name}_NAME", "t")
        monkeypatch.setenv(f"{name}_EMAIL", "t@example.com")
    programs = Programs(tmp_path / "bin")
    monkeypatch.setenv("PATH", f"{programs.bin}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.chdir(repo.folder)
    monkeypatch.setattr(sys, "path", [*sys.path])
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    if "real_pytest" not in request.keywords:
        monkeypatch.setattr(run_tests.Suite, "run", run_quickly)
    programs.program("uv", f'shift; [ "$1" = ruff ] || exec "{sys.executable}" -m "$@"')
    for name, text in FILES.items():
        (repo.folder / name).parent.mkdir(exist_ok=True)
        (repo.folder / name).write_text(text)
    repo.git("add", ".")

    def start(spec=SMALL, tickets=ONE):
        repo.approved_spec(spec)
        return Build(repo, programs, tickets)

    return start
