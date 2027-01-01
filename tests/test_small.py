"""The short route: a small change or a bug goes from the request to the preview without a spec."""

import re
import subprocess
from pathlib import Path

import pytest
from conftest import ENTRY, VITE, App, Build, add_programs

from buildmax import (
    accept,
    approve,
    build,
    changelog,
    decide,
    helper,
    progress,
    review,
    small,
    spec,
    state,
)
from buildmax.state import StateError

LABEL = """\
change: THE button on the start page SHALL say "Get started".
test: none
do: Open the start page.
see: The button says "Get started".
"""
BUG = """\
change: WHEN the cart is empty THE cart SHALL show 0.
test: unit
do: Empty the cart.
see: The total is 0.
"""
START = 'export const Start = () => <button className="big">Start</button>;\n'
TEST = "import cart\n\ndef test_label_1_1_empty(): assert cart.total == 0\n"
SPEC = "Prefix: CSV\nJourney: critical\n\n| CSV-1.1 | Critical | THE app SHALL save. | unit |\n"


class Small(App):
    """The change `label` in a web app on its main branch."""

    def __init__(self, repo, programs, pages):
        self.repo, self.opened = repo, pages
        self.where = (repo.common_dir, "label")
        self.build = Build(repo, programs, None, prepared=True)
        self.build.where = self.where
        self.ticket = lambda: self.saved()["tickets"]["T1"]
        self.build.ticket = lambda _="T1": self.ticket()

    def open(self, text=LABEL):
        return small.open_change(str(self.repo.folder), "label", text)

    def saved(self):
        return state.load(self.repo.common_dir)["label"]

    def finish(self, **files):
        self.build.write({name.replace("__", "."): text for name, text in files.items()})
        names = "\n".join(f"- {name.replace('__', '.')}" for name in files)
        return self.build.finish(message=f"💄 style: label\n\n{names}")


@pytest.fixture
def app(opened, repo, pages):
    (repo.folder / "CLAUDE.md").write_text("<!-- buildmax -->\n")
    (repo.folder / "start.tsx").write_text(START)
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", "app")
    repo.git("branch", "-m", "main")
    programs = opened(prepared=True).programs
    add_programs(programs)
    return Small(repo, programs, pages)


# From the request to the preview


def test_a_wording_change_goes_from_the_request_to_live_without_a_spec(app):
    shown = app.open()
    assert "start the agent `buildmax:helper`" in shown
    assert "brief T1 label" in shown
    assert f"{build.SCRIPT} start label" in shown
    brief = helper.brief(app.build.work())
    assert 'LABEL-1.1 | Trivial | THE button on the start page SHALL say "Get started".' in brief
    for text in ("Write a test", "docs/specs/label.md", "Spec: "):
        assert text not in brief

    app.finish(start__tsx=START.replace("Start<", "Get started<"))
    shown = app.next()
    assert app.shown()["url"] in shown
    assert "The review found" not in shown
    assert app.data()["steps"][0]["see"] == 'The button says "Get started".'

    assert "accepted label" in accept.answer("/buildmax:accept all passed", str(app.repo.folder))
    assert "changelog entry" in app.next()
    changelog.take(*app.where, ENTRY)
    shown = app.next()
    assert "label is shipped" in shown
    assert "from the request" in shown
    assert app.repo.git("branch", "--format=%(refname:short)") == "main"  # feat/label is gone.
    assert "docs/specs" not in app.repo.git("show", "main:CHANGELOG.md")
    assert not app.build.rows("acceptance tests")
    assert app.build.rows("tests")


def test_the_own_folder_is_named_after_the_change_also_beside_a_branch_of_that_name(app):
    other = app.repo.worktree(app.repo.folder.parent / "other", "label")
    (app.repo.folder / "notes").write_text("half done")

    app.open()

    folder = app.repo.folder.parent / "repo-tickets" / "label"
    assert app.repo.git("-C", str(folder), "branch", "--show-current") == "feat/label"
    assert app.repo.git("-C", str(other), "branch", "--show-current") == "label"


def test_a_bug_fix_comes_with_a_test_that_failed_first(app):
    app.open(BUG)
    assert "Write a test" in helper.brief(app.build.work())
    with pytest.raises(StateError, match=r"No failing test was seen yet for LABEL-1\.1"):
        app.finish(cart__py="total = 0\n")
    (app.repo.folder / "cart.py").unlink()
    app.build.write({"test_cart.py": TEST})
    app.build.red()
    app.finish(cart__py="total = 0\n", test_cart__py=TEST)
    assert "is open" in app.next()


def test_a_bug_that_was_called_wording_needs_its_test_after_all(app):
    app.open()
    with pytest.raises(StateError, match=r"(?s)cart\.py.*LABEL-1\.1.* red T1 label"):
        app.finish(cart__py="total = 0\n")
    with pytest.raises(StateError, match="No failing test"):
        app.build.finish(message="")
    (app.repo.folder / "cart.py").unlink()
    app.build.write({"test_cart.py": TEST})
    app.build.red()
    assert "Finished" in app.finish(cart__py="total = 0\n", test_cart__py=TEST)
    assert "is open" in app.next()


@pytest.mark.parametrize(
    ("before", "after", "is_logic"),
    [
        ("<b>Start, {name}</b>", "<b>\n  Get it, {name}!\n</b>", False),
        ("return <b>A</b>;", "return (\n  <b>\n    A much longer text\n  </b>\n);", False),
        ('<b className="a">A</b>', '<b className="b" title="Now">A</b>', False),
        ("<p>A</p>", "<p>A</p>\n<p>New line</p>", False),
        ('say("Too long");', 'say("At most 20");', False),
        ('if (kind === "admin") {', 'if (kind === "user") {', True),
        ("if (a > b && c < d) {", "if (a > c && c < d) {", True),
        ("say(`${a} left`);", "say(`${a + 1} left`);", True),
        ("limit = 10", "limit = 20", True),
        ("<b onClick={go}>A</b>", "<b onClick={stop}>A</b>", True),
        ("() => go(x) || <b />", "() => stop(x) || <b />", True),
    ],
)
def test_only_words_and_looks_need_no_test(before, after, is_logic):
    assert (small.skeleton(before) != small.skeleton(after)) is is_logic


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("do: Open the start page.\n", "", "needs do and see"),
        ("SHALL say", "says", "SHALL"),
        ("test: none", "test: no", "test level"),
        ("change:", "changes", "format"),
    ],
)
def test_a_request_that_is_not_complete_opens_nothing(app, old, new, reason):
    with pytest.raises(StateError, match=reason):
        app.open(LABEL.replace(old, new))
    assert state.load(app.repo.common_dir) == {}


def test_a_project_without_buildmax_is_left_alone(app):
    app.commit(CLAUDE__md="x")
    with pytest.raises(StateError, match="as usual"):
        app.open()
    assert app.repo.git("branch", "--show-current") == "main"


def test_a_cancelled_change_can_go_on_later(app, capsys):
    app.repo.git("config", "buildmax.tickets", "on")
    app.open()
    decide.main("cancel", "")
    build.main("check", "")
    assert "brief T1 label" in capsys.readouterr().out


# Beside other work


def test_it_does_not_wait_for_an_open_feature_or_files_that_are_not_committed(app):
    app.repo.git("switch", "-q", "-c", "other")
    state.create(app.repo.common_dir, "other")
    app.commit(**{"package-lock__json": "{}"})
    app.repo.git("branch", "-f", "main")
    app.commit(half__py="x = 1\n")
    (app.repo.folder / "start.tsx").write_text("mine")
    (app.repo.folder / ".env.local").write_text("A=1")
    install = "mkdir -p node_modules/.bin"
    app.build.programs.program("osv-scanner", "exit 128")
    app.build.programs.program("npm", f'if [ "$1" = ci ]; then {install}; else {VITE}; fi')
    app.open()
    folder = Path(app.build.work().folder)
    assert folder != app.repo.folder
    assert not (folder / "half.py").exists()
    assert (folder / ".env.local").read_text() == "A=1"
    app.finish(start__tsx=START.replace("Start<", "Go<"))
    app.next()
    # No name is needed: only one of the two has a preview.
    assert "accepted label" in accept.answer("/buildmax:accept all passed", str(app.repo.folder))
    app.next()
    changelog.take(*app.where, ENTRY)
    assert "label is shipped" in app.next()
    assert not folder.exists()
    assert list(state.load(app.repo.common_dir)) == ["other"]
    assert (app.repo.folder / "start.tsx").read_text() == "mine"


# The switch to the full route


@pytest.fixture
def behind(app):
    """The app, with code behind a critical journey, as the commit of its helper says."""
    (app.repo.folder / "docs/specs").mkdir(parents=True)
    (app.repo.folder / "docs/specs/csv.md").write_text(SPEC)
    (app.repo.folder / "migrations").mkdir()
    (app.repo.folder / "api").mkdir()
    app.commit(save__ts="go(1);\n", main__py="x = 1\n", other__ts="go(1);\n")
    app.repo.git("commit", "-q", "--amend", "-m", "x\n\nSpec: CSV-1.1 (docs/specs/csv.md)")
    app.commit(late__ts="go(1);\n")
    return app


@pytest.mark.parametrize(
    ("files", "reason"),
    [
        ({"migrations/2.sql": "SELECT 1;"}, r"stored data.*migrations/2\.sql"),
        ({"api/cart.ts": "go(1);"}, r"API contract.*api/cart\.ts"),
        ({"main.py": '@app.get("/cart")\ndef cart(): ...\n'}, r"API contract.*main\.py"),
        ({"save.ts": "go(2);\n"}, r"journey.*save\.ts"),
        ({"test_a.py": "def test_csv_1_1_saves(): pass\n"}, r"Critical criterion.*CSV-1\.1"),
        ({"save.ts": 'go(1);\nsay("Well done");\n', "late.ts": "go(2);\n"}, "journey"),
        ({"late.ts": "go(2);\n", "start.tsx": START.replace("Start<", "Go<")}, None),
    ],
)
def test_each_rule_of_a_large_ticket_is_seen_in_the_real_change(behind, files, reason):
    behind.repo.git("switch", "-q", "-c", "label")
    for name, text in files.items():
        (behind.repo.folder / name).write_text(text)
    behind.commit()
    found = small.too_large(str(behind.repo.folder), "label", {"main": "main"})
    assert re.search(reason, found) if reason else found is None


def test_a_change_that_is_too_large_goes_on_by_the_full_route_with_what_is_built(behind):
    app = behind
    app.open(BUG)
    app.build.write({"test_cart.py": TEST})
    app.build.red()
    app.finish(cart__py="total = 0\n", save__ts="go(2);\n", test_cart__py=TEST)
    for _ in range(2):  # Also when it is asked again.
        shown = app.next()
        assert "cannot ship by the short route" in shown
        assert "journey" in shown
    assert app.opened == []
    assert "save.ts" in app.repo.git("diff", "--name-only", "main", "feat/label")

    script = ["python3", "-I", "-S", spec.__file__, "open", "label"]
    done = subprocess.run(script, cwd=app.repo.folder, capture_output=True, text=True, check=True)
    [row] = re.findall(r"^\| LABEL-1\.1 .*", done.stdout, re.MULTILINE)
    more = "| LABEL-1.2 | Major | THE cart SHALL round. | unit |"
    text = re.sub(r"(?m)^\| <PREFIX>-1\.1 (.|\n)*?\n\n", f"{row}\n{more}\n\n", done.stdout)
    text = text[text.index("# <") : text.index("## Open")] + "## Open questions\n\n- None.\n"
    text = re.sub("Journey: .*", "Journey: critical", text.replace("<PREFIX>", "LABEL"))
    (app.repo.folder / "docs/specs/label.md").write_text(re.sub("<[^>]+>", "words", text))
    assert "- Major: LABEL-1.2\n" in approve.approve(*app.where)
    app.commit()
    build.start_build(*app.where, None)
    assert app.ticket()["criteria"] == ["LABEL-1.2"]
    with state.change(*app.where) as current:
        build.finish_ticket(current, "T1")
    assert "buildmax:reviewer" in app.next()
    assert "THE cart SHALL round" in review.brief(*app.where)


# The progress


def test_a_small_change_shows_its_start_and_its_end(app):
    shown = app.open()
    assert shown.index("  0%\nBuild: label, 0 min") < shown.index("buildmax:helper")
    assert shown.count("progress.py") == 1
    app.finish(start__tsx=START.replace("Start<", "Get started<"))
    shown = app.next()
    assert shown.index("  100%\nBuild: label, 0 min") < shown.index("The preview of label is open")


def test_a_small_change_starts_without_its_progress(app, monkeypatch):
    monkeypatch.setattr(progress, "change", lambda *_: 1 / 0)
    assert "brief T1 label" in app.open()
