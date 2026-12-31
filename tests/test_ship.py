"""What comes after the user accepted: the newest main, the last checks, the entry, the pull request."""

import json
import re
from datetime import date

import pytest
from conftest import SPEC, TESTS

from buildmax import build, changelog, decide, helper, log, state
from buildmax.state import StateError

ENTRY = """\
Download a month as a file

A bookkeeper can now take all payments of a month to another program.

- `test_a.py`: Added the tests
"""
TODAY = date.today().isoformat()  # noqa: DTZ011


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


# From acceptance to the pull request


def test_accepting_leads_to_the_checks_one_entry_and_a_branch_that_is_ready(shipped):
    assert "changelog entry" in shipped.next()
    shown = shipped.entry()
    assert "ready to merge into main" in shown
    assert "Secrets: none" in shown
    assert f"## {TODAY}\n\n### [1] — Download a month as a file\n" in shipped.changelog()
    assert "Spec: CSV (docs/specs/feature.md)" in shipped.changelog()
    assert shipped.git("log", "-1", "--format=%(trailers)") == "Spec: CSV (docs/specs/feature.md)"
    for action in ("acceptance tests", "tests", "critical journeys", "secrets of the branch"):
        rows = shipped.app.build.rows(action)
        assert all(row["seconds"] is not None for row in rows)
    before = shipped.git("rev-parse", "HEAD")
    assert shipped.next() == shown
    assert shipped.git("rev-parse", "HEAD") == before
    assert shipped.outcomes("secrets of the branch")[-1] == "reused"
    assert shipped.app.shown()["outcome"] == "accepted"


def test_a_main_branch_that_moved_is_taken_in_without_asking_for_acceptance_again(shipped):
    shipped.on_main(CHANGELOG__md="# Changelog\n\n## 2020-01-01\n\n### [7] — Old\n", other__py="")
    assert "[8] — Download" in shipped.entry() + shipped.changelog()
    assert shipped.app.shown()["number"] == 1
    # Another feature takes the same number and the same place.
    taken = f"# Changelog\n\n## {TODAY}\n\n### [8] — Other\n\n## 2020-01-01\n\n### [7] — Old\n"
    shipped.on_main(CHANGELOG__md=taken, other__py="x = 1\n")
    assert "ready to merge" in shipped.next()
    numbers = re.findall(r"^### (.+)", shipped.changelog(), re.MULTILINE)
    assert numbers == ["[9] — Download a month as a file", "[8] — Other", "[7] — Old"]
    assert shipped.git("status", "--porcelain") == ""
    assert shipped.app.shown()["number"] == 1


def test_a_conflict_with_main_goes_to_a_helper_and_the_app_is_accepted_again(shipped):
    shipped.on_main(package__json="{}")
    shipped.app.commit(package__json='{"name": "shop"}')
    with state.change(*shipped.where) as current:  # As if the user had accepted this too.
        for key in ("preview", "review"):
            current[key]["commit"] = shipped.git("rev-parse", "HEAD")
    assert "brief R1 feature" in shipped.next()
    assert "brief R1 feature" in shipped.next()  # Also after an interruption.
    assert "changed the same lines in package.json" in helper.brief(shipped.app.build.work("R1"))
    shipped.app.build.write({"package.json": '{"name": "shop", "x": 1}'}, "R1")
    shipped.app.build.finish("R1", message="🔧 chore: both")
    assert shipped.git("rev-list", "--count", "main..HEAD^2") == "0"
    assert "package.json" in build.changed_code(
        shipped.repo.common_dir, shipped.app.saved(), shipped.app.shown()["commit"], "HEAD"
    )


def test_work_that_main_has_already_needs_no_pull_request(shipped):
    shipped.on_main()
    shipped.git("-C", str(shipped.main), "merge", "-q", "feature")
    assert "main has all the work of feature already" in shipped.next()


def test_an_entry_that_was_written_and_not_committed_is_written_again(shipped):
    shipped.entry()
    shipped.git("reset", "-q", "--soft", "HEAD^")
    assert "ready to merge" in shipped.next()
    assert shipped.changelog().count("### [") == 1


# Problems


def test_a_failed_test_goes_to_the_build_and_then_the_user_decides_for_this_code_only(shipped):
    shipped.on_main(test_main__py="import first\n")
    assert "brief R1 feature" in shipped.next()
    assert "with the newest main: 3 tests; failed" in helper.brief(shipped.app.build.work("R1"))
    for id in ("R1", "R2"):  # The helper says that it is repaired, and it is not.
        with state.change(*shipped.where) as current:
            build.finish_ticket(current, id)
        shown = shipped.next()
    assert "`/buildmax:cancel INT-3.1 <reason>` lets this code pass" in shown
    decide.main("cancel", "INT-3.1 main is broken, and that is repaired apart")
    assert "Let pass by the user" in shipped.entry()

    shipped.app.commit(shop__py="NEW = 1\n")
    [finding] = [each for each in shipped.findings().values() if "accepted" in each]
    assert not build.is_let_pass(*shipped.where, shipped.app.saved(), finding)


LEAK = {"RuleID": "github-pat", "StartLine": 1, "File": "key.py"}


@pytest.fixture
def leaked(shipped):
    """A secret in an older commit of the branch, which its newest commit took out again."""

    def leak(**files):
        shipped.app.commit(**files)
        made = shipped.git("rev-parse", "HEAD")
        found = json.dumps([{**LEAK, "Commit": made, "Fingerprint": f"{made}:key.py:github-pat:1"}])
        shipped.programs.program(
            "gitleaks",
            f"case \"$*\" in *--staged*) echo '[]'; exit;; esac\n"
            f"if grep -q {made} .gitleaksignore 2>/dev/null || ! git merge-base --is-ancestor {made} "
            f"HEAD; then echo '[]'; else echo '{found}'; exit 1; fi",
        )
        return made

    made = leak(README__md="x")
    return shipped, made


def test_a_leaked_secret_never_passes_and_a_false_alarm_is_allowed_one_at_a_time(leaked, capsys):
    shipped, made = leaked
    shown = shipped.next()
    assert f"A secret (github-pat) is in key.py, line 1, of the commit {made[:8]}" in shown
    assert "false alarm: <why>" in shown
    decide.main("cancel", "SEC-1.1 I do not care")
    assert "can never pass" in capsys.readouterr().out
    assert "waits for the user" in shipped.next()
    decide.main("cancel", "SEC-1.1 false alarm: a made-up key")
    assert (shipped.repo.folder / ".gitleaksignore").read_text() == (
        f"# false alarm: a made-up key\n{made}:key.py:github-pat:1\n"
    )
    assert "Reason: false alarm: a made-up key" in shipped.entry()


def test_a_real_secret_is_taken_out_of_the_history(leaked):
    shipped, made = leaked
    shipped.next()
    decide.main("retry", "SEC-1.1")
    files = shipped.git("ls-tree", "-r", "HEAD")
    assert "changelog entry" in shipped.next()
    assert shipped.git("rev-list", "--count", "main..HEAD") == "1"
    assert made not in shipped.git("rev-list", "HEAD")
    assert shipped.git("ls-tree", "-r", "HEAD") == files


def test_a_check_that_cannot_run_waits_and_runs_again(shipped):
    shipped.programs.program("gitleaks", "exit 1")
    assert "search for secrets did not work" in shipped.next()
    shipped.programs.program("gitleaks", "echo '[]'")
    assert "changelog entry" in shipped.next()


@pytest.mark.parametrize(
    ("before", "text"), [(False, "brief R1 feature"), (True, "need work of their own: a 1.0")]
)
def test_only_a_package_problem_that_the_feature_brings_stops_it(shipped, before, text):
    problem = {
        "package": {"ecosystem": "npm", "name": "a", "version": "1.0"},
        "groups": [{"ids": ["GHSA-1"], "max_severity": "9.8"}],
        "vulnerabilities": [{"id": "GHSA-1"}],
    }
    shipped.programs.program(
        "osv-scanner",
        'for last; do :; done; side="$(dirname "$(dirname "$last")")"\n'
        f'echo \'{{"results": [{{"source": {{"path": "/x/after/0/l"}}, "packages": '
        f"[{json.dumps(problem)}]}}"
        + (
            f", {json.dumps({'source': {'path': '/x/before/0/l'}, 'packages': [problem]})}"
            if before
            else ""
        )
        + "]}'; exit 1",
    )
    shipped.programs.program("npm")
    shipped.on_main(**{"package-lock__json": "{}"})
    shown = shipped.next()
    shown += shipped.entry() if before else ""
    assert text in shown
    assert len(shipped.app.build.rows("problem of main")) == (2 if before else 0)
    if before:
        return
    for id in ("R1", "R2"):
        with state.change(*shipped.where) as current:
            build.finish_ticket(current, id)
        shipped.next()
    decide.main("cancel", "PKG-3.1 it never reaches a user")
    shown = shipped.entry()
    assert "no serious security problem" not in shown
    assert "GHSA-1. Reason: it never reaches a user (PKG-3.1)" in shown


# Critical journeys

CRITICAL = """printf '<testsuites><testsuite><testcase classname="e" name="CSV journey">%s</testcase>\
</testsuite></testsuites>' "$SAYS" > "$PLAYWRIGHT_JUNIT_OUTPUT_FILE"; [ -z "$SAYS" ]"""


@pytest.fixture
def critical(make, tmp_path):
    app = make(SPEC, {"test_a.py": TESTS["test_a.py"]})
    app.build.programs.program("playwright", CRITICAL, app.repo.folder / "node_modules/.bin")
    return Shipped(app, tmp_path / "main").accept()


def test_a_critical_journey_gets_one_browser_test_which_needs_no_new_acceptance(
    critical, monkeypatch
):
    assert "brief R1 feature" in critical.next()
    work = critical.app.build.work("R1")
    assert (
        'e2e/feature.e2e.ts, as a user walks it, with a name that starts with "CSV journey:"'
        in helper.brief(work)
    )
    (critical.repo.folder / "e2e").mkdir()
    critical.app.build.write({"e2e/feature.e2e.ts": "test('CSV journey: download')"}, "R1")
    monkeypatch.setenv("SAYS", "<failure>no button</failure>")
    with pytest.raises(StateError, match="no button"):
        critical.app.build.finish("R1", message="✅ test: x\n\n- e2e/feature.e2e.ts")
    monkeypatch.setenv("SAYS", "")
    critical.app.build.finish("R1", message="✅ test: x\n\n- e2e/feature.e2e.ts")
    assert "changelog entry" in critical.next()
    assert critical.outcomes("critical journeys")[-1] == "reused"
    assert critical.app.shown()["number"] == 1


def test_a_missing_browser_is_said_with_the_command_and_the_user_can_go_on(critical, monkeypatch):
    (critical.repo.folder / "e2e").mkdir()
    critical.app.commit(**{"e2e/feature__e2e__ts": "test('CSV journey: download')"})
    monkeypatch.setenv("SAYS", "<failure>Executable doesn't exist at x</failure>")
    assert "`npx playwright install --only-shell chromium`" in critical.next()
    decide.main("cancel", "JRN-1.1 I walked it myself")
    assert "changelog entry" in critical.next()


# The pull request


@pytest.fixture
def remote(shipped, tmp_path):
    shipped.git("init", "-q", "--bare", "-b", "main", str(tmp_path / "remote"))
    shipped.git("remote", "add", "origin", str(tmp_path / "remote"))
    shipped.git("push", "-q", "origin", "main")
    shipped.programs.program(
        "gh",
        '[ "$2" != list ] || cat "$0.url" 2>/dev/null\nfor last; do :; done\n'
        '[ "$2" = list ] || cp "$last" "$0.body"\n'
        '[ "$2" != create ] || echo https://github.com/me/shop/pull/1 | tee "$0.url"',
    )
    return shipped


def test_the_pull_request_opens_with_what_was_accepted_and_is_kept_up_to_date(remote):
    assert "https://github.com/me/shop/pull/1" in remote.entry()
    body = (remote.programs.bin / "gh.body").read_text()
    assert body.startswith("A bookkeeper can now")
    assert "- CSV-1.1: passed. WHEN the user downloads" in body
    assert "- CSV-1.3: not tested, because it is looks or wording." in body
    assert "passed each of its steps (1)" in body
    assert remote.git("rev-parse", "origin/feature") == remote.git("rev-parse", "HEAD")

    # Main moves at the remote only.
    remote.on_main(other__py="")
    remote.git("push", "-q", "origin", "main")
    remote.git("-C", str(remote.main), "reset", "-q", "--hard", "HEAD^")
    remote.next()
    assert remote.git("show", "origin/feature:other.py") == ""
    calls = [call.split()[1] for call in remote.programs.calls("gh")]
    assert calls == ["list", "create", "list", "edit"]


@pytest.mark.parametrize(
    ("script", "reason"),
    [
        ("echo 'To get started, run: gh auth login' >&2; exit 4", "`gh auth login`"),
        ("exit 1", "failed"),
    ],
)
def test_without_github_the_branch_is_ready_and_nothing_is_sent(remote, script, reason):
    remote.programs.program("gh", script)
    shown = remote.entry()
    assert "ready to merge" in shown
    assert reason in shown
    assert "feature" not in remote.git("ls-remote", "origin")


def test_a_remote_that_cannot_be_reached_stops_before_the_checks(remote):
    remote.git("remote", "set-url", "origin", "/nowhere")
    with pytest.raises(StateError, match="internet connection"):
        remote.next()


# The entry


@pytest.mark.parametrize(
    ("old", "expected"),
    [
        ("# Changelog\n\nWords.\n", "# Changelog\n\nWords.\n\n## D\n\n### [1] — E\n"),
        ("# C\n\n## D\n\n### [4] — A\n", "# C\n\n## D\n\n### [5] — E\n\n### [4] — A\n"),
        ("# C\n\n## C\n\n### [4] — A\n", "# C\n\n## D\n\n### [5] — E\n\n## C\n\n### [4] — A\n"),
        ("# C\n\n## [1.2.0]\n- x\n", "# C\n\n## D\n\n### [1] — E\n\n## [1.2.0]\n- x\n"),
        ("# C\r\n\r\n## C\r\n", "# C\r\n\r\n## D\r\n\r\n### [1] — E\r\n\r\n## C\r\n"),
    ],
)
def test_the_entry_goes_on_top_with_the_next_number_in_any_changelog(old, expected):
    assert changelog.with_entry(old, "E", "D") == expected


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("## Title\n\nWords.\n\n- `a`: Added x", "headline"),
        ("Title\n\n- `a`: Added x", "one to three sentences"),
        ("Title\n\nWords.\n\n- Added x", "lines such as"),
        ("Title\n\nWords.\n\n- `a`: Added x\n\nCo-Authored-By: x", "who or what wrote it"),
    ],
)
def test_an_entry_in_another_form_is_refused(text, reason):
    with pytest.raises(StateError, match=reason):
        changelog.take("", "feature", text)


# A preview that cannot open


def test_the_user_can_go_on_without_a_preview(sound, tmp_path):
    shipped = Shipped(sound, tmp_path / "main")
    shipped.programs.program("npm", "exit 2")
    shipped.app.guide()
    decide.main("cancel", "ACC-1.1 the build runs only on the server")
    assert "changelog entry" in shipped.next()
    assert log.rows(*shipped.where)[-1]["action"] != "open preview"
