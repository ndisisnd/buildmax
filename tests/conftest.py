import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from contextlib import suppress
from pathlib import Path

import pytest

from buildmax import (
    accept,
    approve,
    branches,
    build,
    changelog,
    helper,
    log,
    review,
    run_tests,
    show,
    spec,
    state,
)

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

# What git does for a project of years takes time in a test, and so does each wait for the disk.
os.environ.update(
    GIT_AUTHOR_NAME="t",
    GIT_AUTHOR_EMAIL="t@example.com",
    GIT_COMMITTER_NAME="t",
    GIT_COMMITTER_EMAIL="t@example.com",
    GIT_CONFIG_NOSYSTEM="1",
    GIT_CONFIG_COUNT="2",
    GIT_CONFIG_KEY_0="maintenance.auto",
    GIT_CONFIG_VALUE_0="false",
    GIT_CONFIG_KEY_1="core.fsync",
    GIT_CONFIG_VALUE_1="none",
)
os.fsync = lambda _: None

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

    def __init__(self, folder, first=None):
        self.folder = folder
        self.common_dir = str(folder / ".git")
        if first:  # A copy is faster than three times git.
            shutil.copytree(first, folder)
            return
        folder.mkdir()
        self.git("init", "-q", "-b", "feature")
        shutil.rmtree(folder / ".git/hooks")  # Only samples.
        (folder / ".git/hooks").mkdir()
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

    def approved_spec(self, text=SPEC, branch=None):
        """Open the feature of this branch, with a spec that is approved and committed.

        With `branch`, the branch gets this name first, and the feature records it.
        """
        if branch:
            self.git("branch", "-m", branch)
        state.create(self.common_dir, "feature", **({"branch": branch} if branch else {}))
        self.write_spec(text)
        self.git("commit", "-q", "--allow-empty", "-m", "files")
        approve.approve(self.common_dir, "feature")

    def worktree(self, folder, branch):
        self.git("worktree", "add", "-q", "-b", branch, str(folder))
        return folder


def read_worktrees(common_dir):
    """Stand in for `spec.worktrees`: read what git keeps, because the tests ask this 1,500 times."""
    linked = sorted(Path(common_dir, "worktrees").glob("*"))
    places = [
        (Path(common_dir), os.path.dirname(common_dir)),
        *((each, (each / "gitdir").read_text().strip()[: -len("/.git")]) for each in linked),
    ]
    found = {}
    for kept, folder in places:
        head = (kept / "HEAD").read_text().strip()
        lock = [f"locked {each.read_text().strip()}".strip() for each in kept.glob("locked")]
        found[head.partition("refs/heads/")[2]] = [f"worktree {folder}", *lock]
    return {branch: lines for branch, lines in found.items() if branch}


@pytest.fixture(autouse=True)
def quick_worktrees(monkeypatch):
    monkeypatch.setattr(spec, "worktrees", read_worktrees)


@pytest.fixture(scope="session")
def first(tmp_path_factory):
    return Repo(tmp_path_factory.mktemp("first") / "repo").folder


@pytest.fixture
def repo(tmp_path, first):
    return Repo(Path(tmp_path).resolve() / "repo", first)


def planned(*criteria, after=()):
    after = list(after)
    return {"title": "A", "criteria": criteria, "after": after, "rule": "none", "why": "Small."}


ONE = [planned(*ALL)]


class Build:
    def __init__(self, repo, programs, tickets, prepared=False):
        self.repo, self.programs = repo, programs
        self.where = (repo.common_dir, "feature")
        if prepared:
            return
        build.start_build(*self.where, tickets)
        build.next_steps(*self.where)

    def ticket(self, id="T1"):
        return state.load(self.repo.common_dir)["feature"]["tickets"][id]

    def write(self, files, id="T1"):
        folder = branches.ticket_folder(self.repo.common_dir, self.ticket(id)["branch"])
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

    def start(spec=SMALL, tickets=ONE, prepared=False, branch=None):
        if not prepared:
            repo.approved_spec(spec, branch)
        return Build(repo, programs, tickets, prepared)

    return start


# As vite builds a page of an app that lives under /shop/.
PAGE = '<html><head><script type="module" src="/shop/assets/index.js"></script></head></html>'
VITE = f"mkdir -p dist/assets && echo x > dist/assets/index.js && echo '{PAGE}' > dist/index.html"
SERVES = 'echo "  Local:   http://localhost:$5/shop/"\nexec sleep 60'
PACKAGE = {"scripts": {"build": "vite build"}, "devDependencies": {"vite": "8"}}
LOCK = {"root": ".", "stack": "web", "packageManager": "npm"}
LOCK["commands"] = {"test": "vitest"}
TESTS = {
    "test_a.py": "def test_csv_1_1_gives_all(): pass\ndef test_csv_1_2_keeps(): pass\n",
    "test_b.py": "def test_other(): assert False\n",
}
GUIDE = """\
do: Press Download.
see: A file with "</script>" in its name.
covers: CSV-1.1
"""


class App:
    """A web app of which everything is built and reviewed."""

    def __init__(self, build, opened):
        self.build, self.repo, self.where, self.opened = build, build.repo, build.where, opened

    def saved(self):
        return state.load(self.repo.common_dir)["feature"]

    def shown(self):
        return self.saved()["preview"]

    def commit(self, **files):
        for name, text in files.items():
            (self.repo.folder / name.replace("__", ".")).write_text(text)
        self.repo.git("add", ".")
        self.repo.git("commit", "-q", "--allow-empty", "-m", "work")

    def reviewed(self):
        with state.change(*self.where) as current:
            build.finish_ticket(current, "T1")
        commit = re.search(r"report feature (\w+)", review.brief(*self.where))[1]
        review.report(*self.where, commit, "none")

    def next(self):
        return build.next_steps(*self.where)

    def guide(self, text=GUIDE):
        return build.next_steps(*self.where, text)

    def paste(self, *marks, commit=None):
        """Hand in results as the panel copies them."""
        lines = [f"feature {commit or self.shown()['commit'][:12]}"]
        lines += [f"Step {number}, {mark}" for number, mark in enumerate(marks, 1)]
        return accept.answer(f"/buildmax:accept {chr(10).join(lines)}", str(self.repo.folder))

    def page(self, name="buildmax-guide.js"):
        [found] = Path(self.shown()["folder"]).glob(f"app/dist/**/{name}")
        return found.read_text()

    def data(self):
        return json.loads(re.search(r"^\}\)\((.*)\);$", self.page(), re.MULTILINE)[1])


@pytest.fixture(scope="session")
def prepared(tmp_path_factory):
    """The folder for each app that was made before, because a copy is much faster."""
    base = tmp_path_factory.getbasetemp()
    folder = (base.parent if "PYTEST_XDIST_WORKER" in os.environ else base) / "prepared"
    folder.mkdir(exist_ok=True)
    return folder


@pytest.fixture
def pages(opened, repo, monkeypatch, tmp_path):
    """The pages that the browser is asked to open. The project becomes a web app."""
    pages = []
    monkeypatch.setattr(show.webbrowser, "open", pages.append)
    (tmp_path / "temp").mkdir()
    monkeypatch.setattr(show.tempfile, "tempdir", str(tmp_path / "temp"))
    (repo.folder / "node_modules/.bin").mkdir(parents=True)
    (repo.folder / ".git/info/exclude").write_text("node_modules\n.env.local\n.vercel\n")
    (repo.folder / ".cook/stack.lock.json").write_text(json.dumps({"parts": [LOCK]}))
    (repo.folder / "package.json").write_text(json.dumps(PACKAGE))
    repo.git("add", ".")
    yield pages
    for name in state.load(repo.common_dir):
        show.close(repo.common_dir, name)


def add_programs(programs):
    programs.program("gitleaks", "echo '[]'")
    programs.program("npm", VITE)
    programs.program("vite", SERVES)


@pytest.fixture
def make(opened, repo, tmp_path, prepared, pages):
    """Return a function that makes an app that is built and reviewed, with stand-ins for its tools."""

    def make(spec=SMALL, tests=TESTS):
        files = [path for path in sorted(repo.folder.rglob("*")) if ".git" not in path.parts]
        before = [
            (path.relative_to(repo.folder), path.read_bytes()) for path in files if path.is_file()
        ]
        ready = prepared / hashlib.sha256(repr((spec, tests, before)).encode()).hexdigest()
        copied = ready.exists()
        if copied:
            shutil.rmtree(repo.folder)
            shutil.copytree(ready, repo.folder, symlinks=True)
            os.chdir(repo.folder)
        else:
            repo.git("branch", "main")
        build = opened(spec, None, prepared=copied)
        add_programs(build.programs)
        app = App(build, pages)
        if not copied:
            app.commit(**{name.replace(".", "__"): text for name, text in tests.items()})
            app.reviewed()
            shutil.copytree(repo.folder, tmp_path / "ready", symlinks=True)
            with suppress(OSError):  # Another process was first.
                (tmp_path / "ready").rename(ready)
        return app

    return make


@pytest.fixture
def app(make):
    return make()


@pytest.fixture
def sound(make):
    """An app of which every test passes."""
    return make(tests={"test_a.py": TESTS["test_a.py"]})


ENTRY = """\
Download a month as a file

A bookkeeper can now take all payments of a month to another program.

- `test_a.py`: Added the tests
"""


class Shipped:
    """An accepted app, with a second folder where the main branch moves on."""

    def __init__(self, app, folder):
        self.app, self.repo, self.where = app, app.repo, app.where
        self.git, self.programs, self.next = app.repo.git, app.build.programs, app.next
        self.main = folder

    def accept(self):
        """Note that the user accepted this commit, without the time that a real preview takes."""
        at = self.git("rev-parse", "HEAD")
        with state.change(*self.where) as current:
            serious = [
                id for id, each in current["approved"].items() if each[:5] in ("Criti", "Major")
            ]
            covers = {id: current["approved"][id] for id in serious}
            current["preview"] = {
                "commit": at,
                "reached": at,
                "affected": [],
                "number": 1,
                "outcome": "accepted",
                "url": "",
                "folder": "",
                "process": None,
                "covers": covers,
                "tested": [],
                "steps": [{"do": "x", "see": "y", "covers": "CSV-1.1", "mark": "passed"}],
            }
        return self

    def on_main(self, **files):
        if not self.main.exists():
            self.git("worktree", "add", "-q", str(self.main), "main")
        for name, text in files.items():
            (self.main / name.replace("__", ".")).write_text(text)
        self.git("-C", str(self.main), "add", ".")
        self.git("-C", str(self.main), "commit", "-q", "--allow-empty", "-m", "main")

    def entry(self, text=ENTRY):
        changelog.take(*self.where, text)
        return self.next()

    def changelog(self):
        return self.git("show", "HEAD:CHANGELOG.md")

    def findings(self):
        return self.app.saved()["review"]["findings"]

    def outcomes(self, action):
        return [row["outcome"] for row in self.app.build.rows(action)]


@pytest.fixture
def shipped(sound, tmp_path):
    return Shipped(sound, tmp_path / "main").accept()


MERGES = """made=$(git commit-tree "HEAD^{tree}" -p origin/main -p HEAD -m merge)
git push -q origin $made:refs/heads/main"""


@pytest.fixture
def remote(shipped, tmp_path):
    """The same with a remote that git takes for GitHub, and a stand-in for its tool."""
    address = "https://github.com/me/shop.git"
    shipped.git("init", "-q", "--bare", "-b", "main", str(tmp_path / "remote"))
    shipped.git("config", f"url.{tmp_path / 'remote'}.insteadOf", address)
    shipped.git("remote", "add", "origin", address)
    shipped.git("push", "-q", "origin", "main")
    says = {
        "list": 'cat "$0.url" 2>/dev/null; true',
        "create": 'cp "$last" "$0.body"; echo https://github.com/me/shop/pull/1 | tee "$0.url"',
        "edit": 'cp "$last" "$0.body"',
        "checks": 'cat "$0.checks" 2>/dev/null || { echo "no checks reported" >&2; exit 1; }',
        "merge": MERGES,
    }
    shipped.gh = lambda **answers: shipped.programs.program(
        "gh",
        "for last; do :; done\ncase $2 in\n"
        + "\n".join(f"{name}) {script} ;;" for name, script in {**says, **answers}.items())
        + "\nesac",
    )
    shipped.gh()
    return shipped
