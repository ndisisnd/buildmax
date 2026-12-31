"""Runs the tests of small projects: with the real pytest, and with a stand-in for Vitest."""

import json
import os
import subprocess
import sys

import pytest
from conftest import Programs

from buildmax import log, run_tests, state

SHOP = {
    ".gitignore": "__pycache__\n.pytest_cache\n.env\nnode_modules\n",
    "pytest.ini": "[pytest]\npythonpath = src\ntestpaths = tests\n",
    "src/price.py": "def total(n):\n    return n * 2\n",
    "src/names.py": "def clean(name):\n    return name.strip()\n",
    "tests/test_price.py": "from price import total\ndef test_total():\n    assert total(2) == 4\n",
    "tests/test_names.py": "import names\ndef test_clean():\n    assert names.clean(' a') == 'a'\n",
}


class Project(Programs):
    """A repo with one commit, and a stand-in for uv that starts the real pytest."""

    def __init__(self, repo, folder, monkeypatch):
        super().__init__(folder)
        self.repo, self.folder, self.monkeypatch = repo, repo.folder, monkeypatch
        monkeypatch.setenv("PATH", f"{self.bin}{os.pathsep}{os.environ['PATH']}")
        self.program("uv", f'shift; exec "{sys.executable}" -m "$@"')

    def write(self, files, folder=None):
        for name, text in files.items():
            path = (folder or self.folder) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def commit(self, files, *parts):
        python = {"root": ".", "stack": "python", "source": "cook", "packageManager": "uv"}
        python["commands"] = {"test": "uv run pytest"}
        parts = [{**python, **part} for part in parts or [{}]]
        self.write({**files, ".cook/stack.lock.json": json.dumps({"parts": parts})})
        self.repo.git("add", ".")
        self.repo.git("commit", "-q", "-m", "project")

    def run(self, since="HEAD", folder=None):
        return run_tests.run_tests(str(folder or self.folder), since)

    def rows(self):
        return log.rows(self.repo.common_dir, "feature")

    def outcomes(self):
        return [(row["outcome"], row["detail"]) for row in self.rows()]


@pytest.fixture
def project(repo, tmp_path, monkeypatch):
    return Project(repo, tmp_path / "bin", monkeypatch)


@pytest.fixture
def shop(project):
    project.commit(SHOP)
    return project


# Which tests are related, for Python

APP = {
    "src/app/__init__.py": "",
    "src/app/db.py": "",
    "src/app/pay.py": "from . import db\n",
    "src/app/web.py": "from app.pay import (\n    # The one that pays.\n    pay,\n)\n",
    "tests/conftest.py": "import helpers\n",
    "tests/helpers.py": "",
    "tests/test_db.py": "def test():\n    import app.db as store\n",
    "tests/test_web.py": "from app import other, \\\n    web\n",
    "tests/test_run.py": "run(['python', 'src/app/tool.py'])\n",
    "tests/test_none.py": "import json\n",
    "src/app/tool.py": "",
}


@pytest.mark.parametrize(
    ("changed", "tests"),
    [
        ("src/app/web.py", ["web"]),
        ("src/app/pay.py", ["web"]),
        ("src/app/db.py", ["db", "web"]),
        ("src/app/__init__.py", ["db", "run", "web"]),
        ("src/app/other.py", ["web"]),  # It is deleted, or it is new.
        ("src/app/tool.py", ["run"]),
        ("tests/helpers.py", ["db", "none", "run", "web"]),
        ("tests/test_none.py", ["none"]),
    ],
)
def test_python_tests_are_found_through_their_imports(project, changed, tests):
    project.write(APP)
    found = run_tests.importers(str(project.folder), {*APP, changed}, [changed])
    names = [name for name in sorted(found) if name.startswith("tests/test_")]
    assert names == [f"tests/test_{name}.py" for name in tests]


# A run


def test_only_related_tests_run_and_a_pass_is_reused(shop, tmp_path):
    shop.write({"src/price.py": "def total(n):\n    return n + n\n"})

    passed, shown = shop.run()
    assert passed
    assert "1 test passed" in shown
    assert shop.run()[0]
    shop.repo.git("commit", "-q", "-a", "-m", "work")
    ticket = shop.repo.worktree(tmp_path / "ticket", "ticket")
    assert "passed before" in run_tests.run_tests(str(ticket), "HEAD~1")[1]

    assert len(shop.calls("uv")) == 1
    assert shop.outcomes() == [("passed", "1 test"), ("reused", "")]
    [row] = log.rows(shop.repo.common_dir, "ticket")
    assert (row["outcome"], row["saved_seconds"]) == ("reused", shop.rows()[0]["seconds"])


def test_a_change_to_settings_runs_all_tests_and_says_why(shop):
    shop.write({"pytest.ini": SHOP["pytest.ini"] + "addopts = -ra\n"})
    _, shown = shop.run()
    assert "2 tests passed" in shown
    assert "pytest.ini" in shown


def test_the_full_suite_reuses_a_run_of_all_tests(shop):
    shop.write({"new.sql": ""})
    shop.run()
    shop.run(since=None)
    assert [row["outcome"] for row in shop.rows()] == ["passed", "reused"]


def test_a_change_to_documentation_runs_nothing(shop):
    shop.write({"docs/specs/feature.md": "", "README.md": ""})
    passed, shown = shop.run()
    assert passed
    assert "Nothing changed" in shown
    assert shop.calls("uv") == []


def test_code_without_tests_is_said_to_have_none(shop):
    shop.write({"src/new.py": ""})
    passed, shown = shop.run()
    assert passed
    assert "No test" in shown
    assert shop.outcomes() == [("no tests", "")]


def test_a_failure_is_short_and_its_output_stays_out_of_the_log(shop):
    shop.write({"src/price.py": "def total(n):\n    raise ValueError('hunter2')\n"})

    passed, shown = shop.run()

    assert not passed
    assert "test_total" in shown
    assert "ValueError: hunter2" in shown
    assert len(shown.splitlines()) < 15
    assert shop.outcomes() == [("failed", "1 test; failed: tests.test_price > test_total")]
    assert "hunter2" not in json.dumps(shop.rows())


def test_a_run_that_breaks_before_the_tests_shows_why(shop):
    shop.write({"pytest.ini": "[pytest]\naddopts = --wrong\n"})
    passed, shown = shop.run()
    assert not passed
    assert "--wrong" in shown
    assert [row["outcome"] for row in shop.rows()] == ["failed"]


def test_a_flaky_test_is_reported_and_never_reused(shop, tmp_path):
    flaky = f"""\
from pathlib import Path
def test_other():
    pass
def test_flaky():
    seen = Path({str(tmp_path / "seen")!r})
    if not seen.exists():
        seen.touch()
        raise TimeoutError
"""
    shop.write({"tests/test_flaky.py": flaky})

    passed, shown = shop.run()
    assert passed
    assert "test_flaky" in shown
    shop.run()

    assert shop.outcomes() == [
        ("flaky", "2 tests; flaky: tests.test_flaky > test_flaky"),
        ("passed", "2 tests"),
    ]


def test_a_test_that_needs_the_leftovers_of_another_is_reported(shop):
    dependent = """\
class TestBasket:
    basket = []
    def test_add(self):
        self.basket.append(1)
    def test_count(self):
        assert len(self.basket) == 1
"""
    shop.write({"tests/test_basket.py": dependent})

    passed, shown = shop.run()

    assert passed
    assert "test_count" in shown
    name = "tests.test_basket.TestBasket > test_count"
    assert shop.outcomes() == [("dependent", f"2 tests; dependent: {name}")]
    [[kind, test, file, hash]] = shop.rows()[-1]["unstable"]
    assert (kind, test, file, len(hash)) == ("dependent", name, "tests/test_basket.py", 40)


def test_a_part_of_the_tests_runs_without_the_coverage_target(shop):
    shop.write({"uv.lock": 'name = "pytest-cov"\nname = "pytest-xdist"\n'})
    shop.repo.git("add", ".")
    shop.repo.git("commit", "-q", "-m", "lock")
    shop.program("uv")
    shop.write({"src/price.py": ""})
    shop.run()
    shop.run(since=None)
    related, full = shop.calls("uv")
    assert "--no-cov" in related
    assert "--no-cov" not in full
    assert "-n auto" in full


def test_only_the_tests_with_certain_names_run(shop):
    shop.write({"tests/test_ids.py": "def test_csv_1_1(): pass\ndef test_other(): assert 0\n"})
    files = ["tests/test_ids.py"]
    found = run_tests.run_files(str(shop.repo.folder), files, r"[Cc][Ss][Vv][\W_]\d+[\W_]\d")
    assert found == {("tests.test_ids", "test_csv_1_1"): None}


def test_a_file_that_git_ignores_is_named_when_a_test_fails_in_a_ticket(shop, tmp_path):
    shop.write({".env": "KEY=hunter2\n"})
    ticket = shop.repo.worktree(tmp_path / "ticket", "ticket")
    shop.write({"src/price.py": "total = None\n"}, ticket)
    _, shown = shop.run(folder=ticket)
    assert ".env" in shown
    assert "hunter2" not in shown


# Web

REPORT = """<testsuites><testsuite>
<testcase classname="src/a b.test.ts" name="cart &gt; adds (1)"><failure>boom</failure></testcase>
<testcase classname="src/a b.test.ts" name="cart &gt; other"/>
<testcase classname="src/a b.test.ts" name="left out"><skipped/></testcase>
</testsuite></testsuites>"""
VITEST = f"""
for each; do case "$each" in --outputFile.junit=*) report="${{each#*=}}" ;; esac; done
cat > "$report" <<'EOF'
{REPORT}
EOF
exit 1
"""


@pytest.fixture
def web(project):
    files = {
        "web/package.json": '{"scripts": {"test": "vitest run"}}',
        "web/src/a b.ts": "",
        "web/src/old.ts": "",
        ".gitignore": "node_modules\n",
    }
    test = {"test": "npm run test"}
    project.commit(
        files, {"root": "web", "stack": "web", "packageManager": "npm", "commands": test}
    )
    project.program("vitest", folder=project.folder / "web/node_modules/.bin")
    project.vitest = project.folder / "web/node_modules/.bin/vitest"
    return project


def vitest_calls(web):
    return web.vitest.with_name("vitest.calls").read_text().splitlines()


def test_vitest_chooses_the_related_tests_and_repeats_a_failed_one_by_itself(web):
    web.program("vitest", VITEST, web.vitest.parent)
    web.write({"web/src/a b.ts": "a = 1\n"})

    passed, shown = web.run(since="HEAD~0")

    assert not passed
    assert "cart > adds (1)" in shown
    assert "boom" in shown
    first, alone, in_order = vitest_calls(web)
    assert "--changed=HEAD~0" in first
    assert "shuffle.tests=true" in first
    assert alone.endswith(r"src/a b.test.ts -t ^(cart( > | )adds \(1\))$")
    assert in_order.endswith("src/a b.test.ts")
    assert "shuffle.tests=false" in in_order
    detail = "2 tests; failed: src/a b.test.ts > cart > adds (1)"
    assert web.outcomes() == [("failed", detail)]


@pytest.mark.parametrize("change", ["src/old.ts", "vite.config.ts", "public/a.json"])
def test_vitest_runs_all_tests_when_a_link_can_be_missed(web, change):
    path = web.folder / "web" / change
    if path.exists():
        path.unlink()
    else:
        web.write({f"web/{change}": ""})
    _, shown = web.run()
    [call] = vitest_calls(web)
    assert "--changed" not in call
    assert change in shown


# Other languages, and what goes wrong


def test_another_language_runs_all_tests_of_the_parts_that_changed(project):
    go = {"stack": "go", "packageManager": None, "commands": {"test": "go test ./..."}}
    project.commit({"api/a.go": "", "cli/a.go": ""}, {**go, "root": "api"}, {**go, "root": "cli"})
    project.program("go", 'echo "$PWD" >> "$0.calls"; echo "a_test.go:3: wrong"; exit 1')
    project.write({"api/a.go": "package a\n"})

    passed, shown = project.run()

    assert not passed
    assert "a_test.go:3: wrong" in shown
    assert "all tests" in shown.lower()
    assert project.calls("go") == ["test ./...", str(project.folder / "api")]
    assert [(row["action"], row["outcome"]) for row in project.rows()] == [("tests api", "failed")]


def test_tests_that_hang_are_stopped_with_everything_they_started(project):
    project.monkeypatch.setattr(run_tests, "TIMEOUT", 0.3)
    project.commit({}, {"commands": {"test": "slow"}})
    project.program("slow", 'sleep 30 & echo $! > "$0.pid"; wait')
    project.write({"a.c": ""})

    passed, shown = project.run()

    assert not passed
    assert "did not finish" in shown
    pid = (project.bin / "slow.pid").read_text().strip()
    state_of = subprocess.run(["ps", "-o", "stat=", "-p", pid], check=False, capture_output=True)
    assert state_of.stdout.strip() in (b"", b"Z")


def test_the_command_runs_what_changed_since_the_ticket_began(shop, tmp_path, capfd):
    def run(*args):
        code = run_tests.main(*args)
        shown = capfd.readouterr()
        return code, shown.out + shown.err

    ticket = shop.repo.worktree(tmp_path / "ticket", "ticket")
    shop.monkeypatch.chdir(ticket / "src")
    shop.monkeypatch.setenv("GIT_DIR", shop.repo.common_dir)  # As in a git hook.
    code, shown = run()
    assert code == 1
    assert "not the folder of a ticket" in shown

    base = subprocess.run(["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
    state.create(shop.repo.common_dir, "feature")
    with state.change(shop.repo.common_dir, "feature") as current:
        building = {"status": "building", "branch": "ticket", "base": base.stdout.strip()}
        current.update(step="build", tickets={"T1": building})
    shop.write({"src/price.py": "total = lambda n: n * 2\n"}, ticket)
    assert run() == (0, "1 test passed.\n")
    assert shop.rows()[0]["ticket"] == "T1"
    assert "2 tests passed" in run("all")[1]
    assert run("nonsense")[0] == 1


def test_a_project_without_recorded_tests_is_told_what_to_do(repo):
    with pytest.raises(state.StateError, match="/buildmax:setup"):
        run_tests.run_tests(str(repo.folder), None)
