"""Runs the commit checks as prek does, with stand-ins for the tools and the scanners."""

import json
import os
import shutil

import pytest
from conftest import STAND_IN, Programs

from buildmax import checks, log, results, scans, state

RUFF = "r=0; uv run ruff check {file} || r=1; uv run ruff format --check {file} || r=1; exit $r"
NOTE_FOLDER = 'echo "$PWD" >> "$0.calls"\n'


class Project(Programs):
    """A repo, and the programs that its checks find."""

    def __init__(self, repo, folder, monkeypatch, capfd):
        super().__init__(folder)
        self.repo, self.folder, self.capfd = repo, repo.folder, capfd
        self.monkeypatch = monkeypatch
        monkeypatch.setenv("PATH", f"{self.bin}{os.pathsep}{os.environ['PATH']}")

    def cook(self, **part):
        part = {"root": ".", "stack": "python", "source": "cook", "packageManager": "uv", **part}
        (self.folder / ".cook").mkdir(exist_ok=True)
        (self.folder / ".cook/stack.lock.json").write_text(json.dumps({"parts": [part]}))

    def stage(self, name, text):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        self.repo.git("add", name)

    def check(self, *args, folder=None):
        """Run one check, and return whether the commit may go on, and what the user sees."""
        self.monkeypatch.chdir(folder or self.folder)
        code = checks.main(*args)
        shown = self.capfd.readouterr()
        return code == 0, shown.out + shown.err

    def rows(self, feature="feature"):
        return log.rows(self.repo.common_dir, feature)


@pytest.fixture
def project(repo, tmp_path, monkeypatch, capfd):
    return Project(repo, tmp_path / "bin", monkeypatch, capfd)


def ticket(project, tmp_path):
    """Open a build with ticket T1 in its own worktree, and return that folder."""
    state.create(project.repo.common_dir, "feature")
    with state.change(project.repo.common_dir, "feature") as current:
        building = {"status": "building", "branch": "ticket", "base": "abc"}
        current.update(step="build", tickets={"T1": building})
    return project.repo.worktree(tmp_path / "ticket", "ticket")


# The tools of the project


def test_a_tool_checks_only_the_changed_files_in_the_folder_of_its_part(project):
    project.cook(root="api", commands={"lint": "uv run ruff .", "lintFile": "uv run ruff {file}"})
    project.program("uv", NOTE_FOLDER)
    project.stage("api/src/a b.py", "a = 1\n")

    assert project.check("lint", "api", "api/src/a b.py") == (True, "")

    assert project.calls("uv") == ["run ruff src/a b.py", str(project.folder / "api")]
    [row] = project.rows()
    assert (row["action"], row["outcome"], row["ticket"]) == ("lint api", "passed", None)
    assert row["seconds"] > 0


def test_a_failed_check_stops_the_commit_and_keeps_code_out_of_the_log(project):
    project.cook(commands={"lint": "uv run ruff .", "lintFile": "uv run ruff {file}"})
    project.program("uv", 'echo "a.py:1 password = hunter2"; exit 1')
    project.stage("a.py", "a = 1\n")

    passed, shown = project.check("lint", ".", "a.py")

    assert not passed
    assert "a.py:1" in shown
    assert "commit again" in shown
    [row] = project.rows()
    assert row["outcome"] == "failed"
    assert "hunter2" not in json.dumps(row)


def test_a_formatting_problem_comes_with_the_command_that_repairs_it(project):
    project.cook(root="api", commands={"lint": "uv run ruff check ."})
    project.program("uv", "exit 1")
    project.stage("api/a.py", "a=1\n")

    passed, shown = project.check("format", "api", "api/a.py")

    assert not passed
    assert "`uv run ruff format a.py`" in shown
    assert "folder api" in shown


@pytest.fixture
def types(project):
    project.cook(commands={"typecheck": "uv run ty check"})
    project.program("uv")
    project.stage("a.py", "a = 1\n")
    project.check("types", ".")
    return project


def test_a_passed_check_is_reused_in_the_folder_of_a_ticket(types, tmp_path):
    types.repo.git("add", ".cook")
    types.repo.git("commit", "-q", "-m", "tools")
    types.check("types", ".")
    folder = ticket(types, tmp_path)

    assert types.check("types", ".", folder=folder)[0]

    assert [(row["outcome"], row["ticket"]) for row in types.rows()][1:] == [
        ("passed", None),
        ("reused", "T1"),
    ]


@pytest.mark.parametrize(
    "change",
    [
        lambda project: project.stage("b.py", "b = 1\n"),
        lambda project: (project.folder / "a.py").write_text("a = 2\n"),
        lambda project: (project.folder / "new.py").write_text(""),
        lambda project: project.cook(commands={"typecheck": "uv run ty check --new"}),
    ],
    ids=["staged", "not staged", "untracked", "command"],
)
def test_a_changed_input_runs_the_check_again(types, change):
    change(types)
    types.check("types", ".")
    assert len(types.calls("uv")) == 2


def test_a_new_version_of_a_tool_runs_the_check_again(types):
    tool = types.bin / "uv"
    tool.unlink()
    shutil.copy(STAND_IN, tool)
    types.check("types", ".")
    with tool.open("a") as file:
        file.write("# a newer version\n")
    types.check("types", ".")
    assert len(types.calls("uv")) == 3


def test_npm_packages_count_by_their_version_and_not_by_how_they_were_installed(project):
    project.cook(stack="web", packageManager="npm", commands={"typecheck": "tsc -b"})
    project.program("tsc", folder=project.folder / "node_modules/.bin")
    project.program("node")
    project.stage(".gitignore", "node_modules")
    project.stage("package.json", "{}")

    def check(**packages):
        lock = project.folder / "node_modules/.package-lock.json"
        lock.write_text(json.dumps({"packages": packages}))
        project.check("types", ".")
        return project.rows()[-1]["outcome"]

    assert check(tsc={"version": "7.0"}) == "passed"
    # `npm ci` also lists what `npm install` left out, because this computer does not need it.
    after_ci = {"tsc": {"version": "7.0", "peer": True}, "mac": {"version": "2", "optional": True}}
    assert check(**after_ci) == "reused"
    assert check(tsc={"version": "7.1"}) == "passed"


def test_a_tool_whose_version_is_not_known_always_runs(project):
    project.cook(source="custom", stack="custom-root", commands={"typecheck": "make types"})
    project.program("make")
    project.check("types", ".")
    project.check("types", ".")
    assert [row["outcome"] for row in project.rows()] == ["passed", "passed"]


def test_web_tools_come_from_the_project_and_never_from_the_computer(project):
    project.cook(stack="web", packageManager="npm", commands={"typecheck": "tsc -b"})
    project.stage("package.json", "{}")
    project.program("tsc")

    passed, shown = project.check("types", ".")
    assert not passed
    assert "`npm install`" in shown
    assert [row["outcome"] for row in project.rows()] == ["failed"]

    project.program("tsc", "exit 0", project.folder / "node_modules/.bin")
    project.program("tsc", "exit 1")
    assert project.check("types", ".")[0]


ESLINT = {"lint": "eslint .", "lintFile": "eslint {file}"}


@pytest.mark.parametrize(
    ("part", "files", "expected"),
    [
        (
            {"stack": "web", "commands": {**ESLINT, "typecheck": "tsc", "floorFile": "sg {file}"}},
            {"biome.json": "{}", "package.json": "{}"},
            {
                "format": checks.FORMATTERS["biome"][0],
                "lint": "eslint {file}",
                "types": "tsc",
                "security": "sg {file}",
            },
        ),
        (
            {"stack": "web", "commands": {}, "pieces": {"format": {"option": "yours:prettier"}}},
            {"package.json": "{}"},
            {"format": checks.FORMATTERS["prettier"][0]},
        ),
        (
            {"stack": "web", "commands": {"lint": "npm run lint"}},
            {"package.json": '{"devDependencies": {"prettier": "^3"}}'},
            {"format": checks.FORMATTERS["prettier"][0], "lint": "npm run lint"},
        ),
        (
            {
                "stack": "python",
                "commands": {"lint": RUFF.replace("{file}", "."), "lintFile": RUFF},
            },
            {},
            {"lint": RUFF},
        ),
        (
            {"stack": "python", "commands": {}, "pieces": {"format": {"option": "yours:black"}}},
            {},
            {"format": checks.FORMATTERS["black"][0]},
        ),
        (
            {
                "stack": "rust",
                "commands": {"lint": "cargo clippy", "lintFile": "rustfmt < {file}"},
            },
            {},
            {"format": checks.FORMATTERS["rust"][0], "lint": "cargo clippy"},
        ),
        (
            {
                "stack": "go",
                "commands": {"lint": "golint ./...", "lintFile": 'golint "./$(dirname {file})"'},
            },
            {},
            {"lint": "golint ./..."},
        ),
        ({"stack": "custom-x", "commands": {"format": "fmt ."}}, {}, {"format": "fmt ."}),
    ],
    ids=["web", "prettier", "prettier package", "ruff", "black", "rust", "go", "custom"],
)
def test_the_commands_come_from_what_cook_recorded(tmp_path, part, files, expected):
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    assert checks.part_checks(part, str(tmp_path)) == expected


def test_a_tool_that_takes_one_file_at_a_time_gets_them_one_by_one(project):
    project.cook(source="custom", commands={"lintFile": 'golint "./$(dirname {file})"'})
    project.program("golint", 'test "$1" != ./x')

    assert not project.check("lint", ".", "x/a.go", "y/b.go")[0]

    assert [call.split()[-1] for call in project.calls("golint")] == ["./x", "./y"]


def test_missing_settings_stop_the_commit(project):
    passed, shown = project.check("lint", ".", "a.py")
    assert not passed
    assert "stack.lock.json" in shown


def test_a_damaged_state_stops_the_commit(project):
    state.create(project.repo.common_dir, "feature")
    (project.folder / ".git/buildmax/state.json").write_text("{")
    passed, shown = project.check("changelog", ".", "CHANGELOG.md")
    assert not passed
    assert "state.json" in shown


# Secrets

LEAK = {"RuleID": "github-pat", "StartLine": 3, "File": "a.py", "Fingerprint": "a.py:github-pat:3"}


def test_a_secret_stops_the_commit_and_is_never_shown_or_logged(project):
    report = json.dumps([{**LEAK, "Match": "hunter2", "Secret": "hunter2"}])
    project.program("gitleaks", f"{NOTE_FOLDER} echo '{report}'; echo hunter2 >&2; exit 1")

    passed, shown = project.check("secrets", ".")

    assert project.calls("gitleaks") == [
        "git --redact --no-banner --report-format json --report-path - --pre-commit --staged",
        str(project.folder),
    ]
    assert not passed
    assert "a.py, line 3" in shown
    assert "a.py:github-pat:3" in shown
    [row] = project.rows()
    assert row["outcome"] == "failed"
    assert "a.py, line 3" in row["detail"]
    assert "hunter2" not in shown + json.dumps(row)


def test_a_clean_secret_scan_is_reused_until_the_commit_changes(project):
    project.program("gitleaks", "echo '[]'")
    project.check("secrets", ".")
    project.check("secrets", ".")
    project.repo.commit("second")
    project.check("secrets", ".")
    assert [row["outcome"] for row in project.rows()] == ["passed", "reused", "passed"]


@pytest.mark.parametrize("script", ["echo '[]'; exit 1", "echo broken hunter2; exit 1", None])
def test_a_secret_scan_that_cannot_run_stops_the_commit(project, script):
    if script:
        project.program("gitleaks", script)
    else:
        project.real_program("git")
        project.monkeypatch.setenv("PATH", str(project.bin))

    passed, shown = project.check("secrets", ".")

    assert not passed
    assert "secret" in shown
    [row] = project.rows()
    assert row["outcome"] == "failed"
    assert "hunter2" not in shown + json.dumps(row)


# Packages


def package(name, *problems, version="1.0"):
    """What osv-scanner reports for one package. A problem is (id, score, word)."""
    return {
        "package": {"name": name, "version": version, "ecosystem": "npm"},
        "groups": [{"ids": [id], "aliases": [id], "max_severity": s} for id, s, _ in problems],
        "vulnerabilities": [
            {"id": id, **({"database_specific": {"severity": word}} if word else {})}
            for id, _, word in problems
        ],
    }


OSV = """
shift 4
{ for path; do case "$path" in
    -L) ;;
    *) cat "$path" ;;
esac; done; } > "$0.read"
sed "s|TEMP|${2%/before/*}|" "$0.answer"
exit """


class Osv:
    """Stands in for osv-scanner, and answers with the problems before and after the change."""

    def __init__(self, project):
        self.project = project
        project.stage("package-lock.json", "old lock\n")
        project.repo.git("commit", "-q", "-m", "lock")
        project.stage("package-lock.json", "new lock\n")

    def answers(self, before=(), after=(), code=1):
        sides = {"before": before, "after": after}
        answer = [
            {"source": {"path": f"TEMP/{side}/0/package-lock.json"}, "packages": list(packages)}
            for side, packages in sides.items()
            if packages
        ]
        (self.project.bin / "osv-scanner.answer").write_text(json.dumps({"results": answer}))
        self.project.program("osv-scanner", OSV + str(code))

    def check(self):
        return self.project.check("packages", ".", "package-lock.json")

    def outcomes(self):
        return [row["outcome"] for row in self.project.rows()]


@pytest.fixture
def osv(project):
    return Osv(project)


@pytest.mark.parametrize(
    ("score", "word", "outcome", "label"),
    [
        ("9.8", None, "failed", "Critical"),
        ("7.0", None, "failed", "High"),
        ("6.9", None, "warning", "Medium"),
        ("3.1", None, "warning", "Low"),
        ("", "HIGH", "failed", "High"),
        ("", "MODERATE", "warning", "Medium"),
        ("", None, "failed", "not rated"),
    ],
)
def test_the_severity_decides_if_a_new_package_problem_stops_the_commit(
    osv, score, word, outcome, label
):
    osv.answers(after=[package("minimist", ("GHSA-1", score, word))])

    passed, shown = osv.check()

    assert (osv.project.bin / "osv-scanner.read").read_text() == "old lock\nnew lock\n"
    assert passed == (outcome == "warning")
    [row] = osv.project.rows()
    assert row["outcome"] == outcome
    assert "minimist 1.0" in row["detail"]
    assert label in row["detail"]
    assert "GHSA-1" in row["detail"]
    assert passed or "minimist 1.0" in shown


def test_a_package_problem_that_was_there_before_does_not_stop_the_commit(osv):
    known = ("GHSA-1", "9.8", None)
    osv.answers(before=[package("a", known)], after=[package("a", known), package("b", known)])
    passed, shown = osv.check()
    assert not passed
    assert "b 1.0" in shown
    assert "a 1.0" not in shown
    osv.answers(before=[package("a", known)], after=[package("a", known, version="1.1")])
    assert osv.check()[0]


@pytest.mark.parametrize("code", [127, None])
def test_a_package_scan_that_cannot_run_stops_the_commit(osv, code):
    if code:
        osv.answers(code=code)
    else:  # The program hangs, as it can without internet.
        osv.project.monkeypatch.setattr(checks.scans, "TIMEOUT", 0.1)
        osv.project.program("osv-scanner", "exec sleep 5")

    passed, shown = osv.check()

    assert not passed
    assert "internet" in shown
    assert osv.outcomes() == ["failed"]


def test_a_clean_package_scan_is_reused_for_less_than_24_hours(osv, monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(results.time, "time", lambda: now[0])
    osv.answers(code=0)
    osv.check()
    osv.project.stage("a.py", "")  # Another file does not matter.
    now[0] += 24 * 3600 - 1
    osv.check()
    now[0] += 1
    osv.check()
    assert osv.outcomes() == ["passed", "reused", "passed"]


# The repo's own policy


def test_a_ticket_branch_cannot_change_the_changelog_and_the_feature_branch_can(project, tmp_path):
    folder = ticket(project, tmp_path)

    passed, shown = project.check("changelog", ".", "CHANGELOG.md", folder=folder)

    assert not passed
    assert "`git restore --staged CHANGELOG.md`" in shown
    assert project.check("changelog", ".", "CHANGELOG.md")[0]
    rows = [(row["ticket"], row["outcome"]) for row in project.rows()]
    assert rows == [("T1", "failed"), (None, "passed")]


def test_the_feature_branch_takes_the_entry_only_when_everything_is_built(project):
    where = (project.repo.common_dir, "feature")
    state.create(*where)
    for status, passes in (("building", False), ("done", True)):
        with state.change(*where) as current:
            only = {"status": status, "branch": "feature", "base": "abc"}
            current.update(step="build", tickets={"T1": only})
        assert project.check("changelog", ".", "CHANGELOG.md")[0] is passes


EXCEPTION = '[[IgnoredVulns]]\nid = "GHSA-1"\nreason = "Only used in tests"\neffectiveUntil = {}\n'


@pytest.mark.parametrize(("until", "kept"), [("2999-01-01", True), ("2020-01-01", False)])
def test_an_exception_for_a_package_holds_until_its_date(project, until, kept):
    project.stage("osv-scanner.toml", EXCEPTION.format(until))
    assert ('id = "GHSA-1"' in scans.exceptions(project.folder)) is kept


@pytest.mark.parametrize(
    "text",
    [
        EXCEPTION.replace("Only used in tests", " ").format("2999-01-01"),
        EXCEPTION.replace("effectiveUntil = {}", ""),
        EXCEPTION.format("2999-01-01") + '[[PackageOverrides]]\nname = "a"\nignore = true\n',
    ],
)
def test_an_exception_without_a_reason_or_a_date_stops_the_check(project, text):
    project.stage("osv-scanner.toml", text)
    project.stage("uv.lock", "x")
    passed, shown = project.check("packages", ".", "uv.lock")
    assert not passed
    assert "needs an id, a reason and the last day" in shown
