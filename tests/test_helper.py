"""Builds tickets of a small Python project as helpers do, with the real git."""

import io
import os
import re
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from conftest import FILES, SMALL, SPEC, STAND_IN, Build, planned

from buildmax import branches, build, decide, helper, outline, run_tests, scans, state
from buildmax.state import StateError

TESTS = """
from csv_file import lines

def test_csv_1_1_gives_every_payment():
    assert lines(["a", "b"]) == "a\\nb"

def test_csv_1_2_keeps_a_bar():
    assert lines(["a|b"]) == "a|b"
"""
CODE = 'def lines(names):\n    return "\\n".join(names)\n'

# The brief


def test_the_brief_holds_all_that_a_helper_needs(opened):
    build = opened()
    shown = helper.brief(build.work())
    for text in (
        "feature-T1",
        "CSV-1.1 | Major | WHEN the user downloads a month THE app SHALL give every payment.",
        "at its test level: CSV-1.1, CSV-1.2.",
        "least code",
        "to reuse",
        "no layer with one user",
        "`Package <name>: ",
        "leaves unused",
        "leave CHANGELOG.md",
        "Its files: docs/specs/feature.md, first, pyproject.toml, pytest.ini\n",
        "Write the code",
        "Spec: CSV-1.1, CSV-1.2, CSV-1.3 (docs/specs/feature.md)",
        *(f'helper.py" {action} T1 feature' for action in ("red", "test", "finish")),
    ):
        assert text in shown
    build.repo.write_spec(SMALL.replace("every payment", "each payment"))
    with pytest.raises(StateError, match="Ask the user to approve"):
        helper.brief(build.work())


WEB = """import x from 'y'
export const load = async () => {}
export default function Page() {
  if (x) {
  }
}
class A {
  run(a) {
  }
}
"""
PYTHON = "class Box:\n    def size(self):\n        pass\n\n\nasync def go():\n    pass\n"


def test_a_brief_starts_from_the_files_that_are_named_in_any_way(opened, capsys):
    build_ = opened()
    top, folder = build_.repo.folder, Path(build_.work().folder)
    (folder / "app/[id]").mkdir(parents=True)
    build_.write({"app/[id]/page.tsx": WEB, "box.py": PYTHON, "main.go": "func main() {}\n"})
    (folder / "broken.py").write_bytes(b"\xff\x00\n")
    (folder / "locked.py").write_text("def x(): pass\n")
    (folder / "locked.py").chmod(0)
    # A full path in the project means the file in the folder of the ticket.
    (top / "box.py").write_text("")
    names = ("app/[id]/page.tsx,", str(top / "box.py"), str(folder / "main.go"))
    helper.main("brief", "T1", "feature", *names, "broken.py", "locked.py")
    assert (
        """

Start here, not a limit:
- app/[id]/page.tsx
  load:2, Page:3, A:7, run:8
- box.py
  Box:1, size:2, go:6
- main.go
- broken.py
- locked.py

Criteria"""
        in capsys.readouterr().out
    )


def test_the_outline_needs_no_semicolons(tmp_path):
    (tmp_path / "a.ts").write_text("""export function one() {
  go(1)
}
class Two {
  async run(
    a: string,
  ) {
    go(a)
  }
}
export const three = () => {
}
""")
    shown = outline.start_here(tmp_path, ["a.ts"])
    assert shown.endswith("\n  one:1, Two:4, run:5, three:11")


def test_a_start_file_that_is_not_in_the_project_is_left_out(opened, tmp_path, capsys):
    work = opened().work()
    outside = tmp_path / "secret.py"
    outside.write_text("def secret(): pass\n")
    Path(work.folder, "out.py").symlink_to(outside)
    Path(work.folder, "way").symlink_to(tmp_path)
    up = os.path.relpath(outside, work.folder)
    none = ("gone.py", "docs", "", "out.py", "way/secret.py", up, str(outside))
    assert helper.main("brief", "T1", "feature", *none) == 0
    assert capsys.readouterr().out == helper.brief(work) + "\n"
    assert "Start here" not in helper.brief(work)


def test_start_files_are_told_apart_from_criteria(opened, capsys):
    opened(tickets=None)
    helper.main("brief", "T1", "feature", "CSV-1.1,", "CSV-1.3", "pytest.ini", "docs/gone-1.1.md")
    shown = capsys.readouterr().out
    assert "limit:\n- pytest.ini\n\nCriteria" in shown
    assert " finish T1 feature CSV-1.1 CSV-1.3 <<" in shown
    with pytest.raises(StateError, match=r"Not in ticket T1: CSV-9\.1"):
        helper.main("brief", "T1", "feature", "CSV-9.1", "pytest.ini")


def test_a_large_ticket_has_one_helper_for_the_tests_and_one_for_the_code(opened):
    build_ = opened(SPEC)
    with pytest.raises(StateError, match="No failing test"):
        helper.take_over(build_.work())
    first = helper.brief(build_.work())
    assert "Write a test" in first
    assert "Write the code." not in first
    assert " finish " not in first

    build_.write({"test_lines.py": TESTS})
    build_.red()
    again = helper.brief(build_.work())  # It still works on the tests, also when another reports.
    assert "test level: CSV-1.1, CSV-1.2. Start" in again
    assert "Write the code." not in again
    build_.write({"test_lines.py": TESTS + "\n"})
    build_.red()
    with pytest.raises(StateError, match="Another helper goes on"):
        build_.finish()
    assert " code T1 feature" in build.next_steps(*build_.where)
    second = helper.take_over(build_.work(), ["test_lines.py"])
    assert "- test_lines.py\n  test_csv_1_1_gives_every_payment:4, " in second
    assert "Write a test" not in second
    assert "which another helper wrote: test_lines.py. Change one only" in second
    assert " finish T1" in second


# Tests fail first


def test_new_tests_must_fail_before_the_code_exists(opened):
    build = opened()
    build.write({"test_lines.py": TESTS})
    with pytest.raises(StateError, match=r"No failing test was seen yet for CSV-1\.1, CSV-1\.2"):
        build.finish()
    assert "test_lines" in build.red()  # The module that it needs is not there yet.
    assert set(build.ticket()["red"]) == {"CSV-1.1", "CSV-1.2"}

    build.write({"csv_file.py": CODE})
    build.red()  # Seen failing before, so it may pass now.


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("def test_csv_1_1_x(): pass\ndef test_csv_1_2_y(): assert 0\n", "test_csv_1_1_x$"),
        ("def test_other(): pass\ndef test_csv_1_2_y(): assert 0\n", "test_other$"),
        ("def test_csv_1_1_x(:\n", "(?s)mistake in the test.*SyntaxError"),
    ],
)
def test_a_test_that_passes_or_is_broken_is_refused_by_name(opened, text, reason):
    build = opened()
    build.write({"test_lines.py": text})
    with pytest.raises(StateError, match=re.compile(reason, re.MULTILINE)):
        build.red()
    assert "red" not in build.ticket()


def test_what_the_commit_checks_would_say_about_the_tests_is_shown_in_time(opened):
    build = opened()
    build.programs.program("lint", 'echo "$1 has bad style"; exit 1')
    build.programs.program("types", "echo 'test_lines.py(2): no type'; echo 'b.py: old'; exit 1")
    build.write({"test_lines.py": TESTS, "csv_file.txt": "x"})
    shown = build.red()
    assert "test_lines.py has bad style" in shown
    assert "test_lines.py(2): no type" in shown
    assert "b.py" not in shown


def test_a_criterion_needs_a_test_with_its_own_id(opened):
    build = opened()
    build.write(
        {"test_lines.py": "def test_csv_1_1_x(): assert 0\ndef test_csv_1_20(): assert 0\n"}
    )
    assert "with the ID in its name: CSV-1.2" in build.red()


def test_vitest_names_the_missing_code_and_the_mistake_in_a_test():
    missing = 'Error: Failed to resolve import "./csv" from "src/a.test.ts". Does the file exist?'
    export = "SyntaxError: The requested module './a' does not provide an export named 'b'"
    assert not helper.MISTAKE.search(missing)
    assert not helper.MISTAKE.search(export)
    assert helper.MISTAKE.search("Error: Transform failed with 1 error:\n[PARSE_ERROR] Unexpected")


def test_a_ticket_of_only_wording_needs_no_test(opened):
    build = opened(tickets=[planned("CSV-1.1"), planned("CSV-1.2", "CSV-1.3")])
    with state.change(*build.where) as current:
        current["tickets"]["T2"]["criteria"] = ["CSV-1.3"]
    build.write({"label.txt": "Download"}, "T2")
    assert "Write a test" not in helper.brief(build.work("T2"))
    assert "CSV-1.3 are on the branch" in build.finish("T2")


# Finishing


@pytest.mark.real_pytest
def test_a_finished_ticket_is_checked_committed_merged_and_counted(opened):
    build = opened()
    build.write({"test_lines.py": TESTS})
    build.red()
    build.write({"csv_file.py": CODE})
    shown = build.finish(message="✨ feat: lines\n\nWords.")

    assert "Code +2 -0, tests +8 -0" in shown
    assert build.ticket()["status"] == "done"
    assert (build.repo.folder / "csv_file.py").exists()
    [row] = build.rows("merge ticket")
    assert (row["ticket"], row["added"], row["tests_added"]) == ("T1", 2, 8)
    message = subprocess.run(
        ["git", "log", "-1", "--format=%B"], capture_output=True, text=True, check=True
    )
    assert message.stdout.strip() == "✨ feat: lines\n\nWords."
    with pytest.raises(StateError, match="Stop"):
        build.finish()


@pytest.fixture
def proven(opened):
    """A small ticket with its tests and code, ready to finish."""
    build = opened()
    build.write({"test_lines.py": TESTS})
    build.red()
    build.write({"csv_file.py": CODE})
    return build


def test_the_files_of_the_user_are_never_overwritten(proven):
    mine = proven.repo.folder / "csv_file.py"
    mine.write_text("mine")
    with pytest.raises(StateError, match=r"(?s)safe on the branch feature-T1.*csv_file\.py"):
        proven.finish()
    assert mine.read_text() == "mine"
    assert proven.ticket()["status"] == "building"

    mine.rename(mine.with_name("other"))
    proven.finish(message="")  # All was committed already.
    assert mine.read_text() == CODE
    assert mine.with_name("other").read_text() == "mine"


def test_a_feature_branch_that_nobody_uses_moves_too(proven):
    proven.repo.git("switch", "-q", "-c", "elsewhere")
    proven.finish()
    proven.repo.git("switch", "-q", "feature")
    assert (proven.repo.folder / "csv_file.py").exists()


def test_commits_that_the_helper_made_itself_are_checked_too(proven):
    hooks = proven.repo.folder / ".git/hooks"
    proven.programs.program("pre-commit", "echo A...Passed; echo bad style; exit 1", folder=hooks)
    folder = proven.work().folder
    for command in (["add", "."], ["commit", "-q", "--no-verify", "-m", "mine"]):
        subprocess.run(["git", *command], cwd=folder, check=True)
    with pytest.raises(helper.FailedTryError, match=r"this:\nbad style$"):
        proven.finish()
    proven.programs.program("pre-commit", folder=hooks)
    proven.finish()


def test_a_new_package_needs_a_reason(proven):
    text = FILES["pyproject.toml"].replace("0.27", "0.28").replace("]", '    "rich>=1",\n]')
    proven.write({"pyproject.toml": text + "line-length = 100\n"})
    with pytest.raises(StateError, match="without a reason: rich\\."):
        proven.finish()
    proven.finish(message="✨ feat: lines\n\nPackage rich: it draws the table.")


def test_new_packages_of_a_web_project_are_found():
    before = '{"dependencies": {"react": "1"}}'
    after = '{"dependencies": {"react": "2"}, "devDependencies": {"@x/y": "1"}}'
    found = [scans.packages("package.json", text) for text in (before, after)]
    assert found[1] - found[0] == {"@x/y"}


# Tests are protected


@pytest.fixture
def large(opened):
    """A large ticket whose test helper is done, and whose code helper wrote the code."""
    build = opened(SPEC)
    build.write({"test_lines.py": TESTS})
    build.red()
    helper.take_over(build.work())
    build.write({"csv_file.py": CODE})
    return build


LOOSE = "def test_csv_1_1(): pass\n"


@pytest.mark.parametrize("step", ["red", "finish"])
def test_the_code_helper_cannot_approve_its_own_change_to_a_test(large, step):
    large.write({"test_lines.py": LOOSE})
    with pytest.raises(StateError, match=r"test_lines\.py.*test helper"):
        getattr(large, step)()
    for again in (large.red, large.finish):  # Also not after it heard so.
        with pytest.raises(StateError, match="test helper"):
            again()
    with pytest.raises(StateError, match="test helper"):
        helper.take_over(large.work())


def test_the_main_thread_starts_a_helper_that_judges_the_changed_tests(large):
    large.write({"test_lines.py": LOOSE})
    with pytest.raises(StateError, match="test helper"):
        large.finish()
    assert " brief T1 feature" in build.next_steps(*large.where)

    shown = helper.brief(large.work())
    assert "You decide about the tests" in shown
    assert "\n-from csv_file import lines\n" in shown
    assert "\n+def test_csv_1_1(): pass" in shown
    large.write({"test_lines.py": TESTS + "\n"})
    with pytest.raises(StateError, match="why"):
        large.red()
    large.red(why="The type check asked for a line.")
    assert large.finish(message="").startswith("Finished")  # The code helper gave the message.
    assert (
        "Tests that changed after they failed:\n- T1: test_lines.py. The type check asked for a line."
        in build.next_steps(*large.where)
    )


def test_the_turn_to_judge_ends_when_the_tests_are_recorded(large):
    large.write({"test_lines.py": LOOSE})
    with pytest.raises(StateError, match="test helper"):
        large.red()
    build.next_steps(*large.where)
    large.write({"test_lines.py": TESTS})
    large.red()  # It undid the change, so there is nothing to explain.
    large.write({"test_lines.py": LOOSE})
    with pytest.raises(StateError, match="test helper"):
        large.red()


def test_a_small_ticket_that_changes_a_risky_file_gets_stronger_tests_before_the_merge(opened):
    small = opened()
    with state.change(*small.where) as current:
        current["risky"] = ["csv_file.py"]
    small.write({"test_lines.py": TESTS})
    small.red()
    small.write({"csv_file.py": CODE})
    with pytest.raises(StateError, match=r"large now.*Another helper"):
        small.finish()
    assert (small.ticket()["size"], small.ticket()["status"]) == ("large", "building")

    assert " brief T1 feature" in build.next_steps(*small.where)
    shown = helper.brief(small.work())
    assert "Add a test only for what can break there" in shown
    assert "You decide" not in shown
    with pytest.raises(StateError, match="Another helper"):  # Not without the second helper.
        small.finish(message="")
    with pytest.raises(StateError, match="Say on stdin"):
        small.red()
    small.write({"test_lines.py": TESTS + "\ndef test_csv_1_1_b(): assert lines([]) == ''\n"})
    small.red(why="An empty month was not tested.")
    assert small.finish(message="").startswith("Finished")
    assert "T1: test_lines.py. An empty month" in build.next_steps(*small.where)


def test_the_folder_of_a_merged_ticket_goes_unless_it_holds_other_work(opened):
    build_ = opened(tickets=[planned("CSV-1.1"), planned("CSV-1.2", "CSV-1.3")])
    folders = [
        branches.ticket_folder(build_.repo.common_dir, f"feature-{id}") for id in ("T1", "T2")
    ]
    Path(folders[1], "notes.txt").write_text("mine")
    with state.change(*build_.where) as current:
        for id in ("T1", "T2"):
            build.finish_ticket(current, id)
    build.next_steps(*build_.where)
    assert [os.path.exists(folder) for folder in folders] == [False, True]
    assert branches.branch_exists(build_.repo.common_dir, "feature-T1")


def test_a_criterion_that_changed_brings_the_test_helper_back(large):
    with state.change(*large.where) as current:
        current["approved"]["CSV-1.2"] = "Minor | THE app SHALL drop it. | unit"
    assert " brief T1 feature" in build.next_steps(*large.where)
    assert "turn" not in large.ticket()


def test_a_small_ticket_reports_that_its_tests_changed(proven):
    proven.write({"test_lines.py": TESTS + "\n"})
    proven.finish()
    assert "failed:\n- T1: test_lines.py. The helper" in build.next_steps(*proven.where)


# Several tickets


def two(opened):
    build = opened(tickets=[planned("CSV-1.1"), planned("CSV-1.2", "CSV-1.3")])
    build.write({"test_a.py": "import a\ndef test_csv_1_1(): assert a.one == 1\n"}, "T1")
    build.write({"test_b.py": "import b\ndef test_csv_1_2(): assert b.one == 1\n"}, "T2")
    for id in ("T1", "T2"):
        build.red(id)
    return build


def test_a_ticket_takes_in_the_others_and_is_tested_again_before_it_merges(opened):
    build = two(opened)
    build.write({"a.py": "one = 1\n"}, "T1")
    build.write({"b.py": "one = 1\n"}, "T2")
    build.finish("T1")
    before = len(build.rows("tests"))
    assert "Code +1 -0, tests +2 -0" in build.finish("T2")
    assert len(build.rows("tests")) == before + 2
    assert {"a.py", "b.py"} <= set(os.listdir(build.repo.folder))


def test_two_tickets_that_finish_at_once_both_arrive(opened, monkeypatch):
    build = two(opened)
    build.write({"a.py": "one = 1\n"}, "T1")
    build.write({"b.py": "one = 1\n"}, "T2")
    monkeypatch.setattr(run_tests, "run_tests", lambda *_: (True, ""))
    with ThreadPoolExecutor() as pool:
        assert all(pool.map(build.finish, ("T1", "T2")))
    assert {"a.py", "b.py"} <= set(os.listdir(build.repo.folder))


def test_the_helper_of_the_later_ticket_resolves_a_conflict(opened):
    build = two(opened)
    build.write({"a.py": "one = 1\n", "both.txt": "from T1\n"}, "T1")
    build.write({"b.py": "one = 1\n", "both.txt": "from T2\n"}, "T2")
    build.finish("T1")
    with pytest.raises(StateError, match=r"both\.txt"):
        build.finish("T2")
    assert (build.repo.folder / "both.txt").read_text() == "from T1\n"

    build.write({"both.txt": "from T1 and T2\n"}, "T2")
    build.finish("T2")
    assert (build.repo.folder / "both.txt").read_text() == "from T1 and T2\n"
    subjects = subprocess.run(
        ["git", "log", "--first-parent", "-2", "--format=%B"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert subjects.stdout.split("\n\n") == [
        "🔧 chore: take in the newest feature",
        "✨ feat: lines",
        "",
    ]


# Three tries


def test_the_third_failed_try_stops_the_ticket_until_the_user_decides(proven, capsys, monkeypatch):
    def finish():
        monkeypatch.setattr(sys, "stdin", io.StringIO("✨ feat: lines"))
        code = helper.main("finish", "T1", "feature")
        return code, capsys.readouterr().out

    proven.write({"csv_file.py": "def lines(names):\n    return 'wrong'\n"})
    for number in (1, 2):
        assert f"try {number} of 3" in finish()[1]
    code, shown = finish()
    assert code == 1
    assert "the ticket is stopped" in shown
    command = shlex.split(build.HELPER)
    result = subprocess.run([*command, "brief", "T1", "feature"], check=False, capture_output=True)
    assert (result.returncode, result.stderr) == (1, b"")
    assert b"Stop, and report" in result.stdout
    assert len(proven.rows("try to finish")) == 3
    assert proven.rows("stop ticket")

    shown = build.next_steps(*proven.where)
    for text in ("csv_1_1", "/buildmax:retry T1", "change the spec", "/buildmax:cancel T1"):
        assert text in shown
    decide.main("retry", "T1 join them with a line break")
    proven.write({"csv_file.py": CODE})
    assert "Finished" in finish()[1]


# What the user lets pass


def test_the_user_lets_the_work_pass_one_check_for_this_code_only(proven, capsys):
    proven.programs.program("gitleaks", "echo '[]'")
    hook = proven.repo.folder / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.symlink_to(STAND_IN)
    hook.with_name("pre-commit.script").write_text("echo bad style; exit 1")
    proven.write({"csv_file.py": "def lines(names):\n    return 'wrong'\n"})
    with pytest.raises(StateError, match=r"csv_1_1"):
        proven.finish()
    decide.main("cancel", "T1 nonsense")
    assert "Nothing was cancelled" in capsys.readouterr().out

    decide.main("cancel", "T1 the test is wrong")
    assert "Now something else stops it: The commit checks stopped" in capsys.readouterr().out
    assert "/buildmax:cancel T1 <reason>` to let" in build.next_steps(*proven.where)
    proven.programs.program("gitleaks", """echo '[{"RuleID": "key"}]'; exit 1""")
    decide.main("cancel", "T1 style does not matter")
    assert "a secret can never pass" in capsys.readouterr().out
    proven.programs.program("gitleaks", "echo '[]'")
    decide.main("cancel", "T1 style does not matter")
    assert "Finished" in capsys.readouterr().out
    assert proven.rows("let pass")[0]["detail"] == "tests: the test is wrong"


def test_a_behaviour_that_was_there_already_is_let_pass_before_there_is_a_message(opened, capsys):
    build_ = opened(tickets=None)
    build_.repo.commit("there.txt")
    build_.write({"test_a.py": "def test_csv_1_1(): pass\ndef test_csv_1_2(): pass\n"})
    with pytest.raises(StateError, match="pass before the code exists"):
        build_.red()
    helper.stop(build_.work(), "The app does this already.")

    decide.main("cancel", "T1 the app does this already")
    assert "something else stops it" not in capsys.readouterr().out
    assert "brief T1 feature" in build.next_steps(*build_.where)
    shown = helper.brief(build_.work())
    assert "Write a test" not in shown
    build_.finish(message="🔧 chore: tests\n\n- test_a.py")
    assert build_.ticket()["status"] == "done"


def test_what_the_user_let_pass_is_checked_again_when_the_code_changes(proven, monkeypatch):
    monkeypatch.setattr(run_tests, "run_tests", lambda *_: (False, "red"))
    with pytest.raises(StateError, match="red"):
        proven.finish()
    gate = proven.ticket()["gate"]
    proven.work().save(passes={"tests": {"code": gate["code"], "why": "x"}})
    proven.write({"csv_file.py": f"{CODE}\nmore = 1\n"})
    with pytest.raises(StateError, match="red"):
        proven.finish()


# Cancel


@pytest.mark.parametrize("name", ["cancel", "retry"])
def test_only_the_user_cancels_or_tries_again_and_the_command_needs_no_question(opened, name):
    opened()
    root = Path(helper.__file__).parents[2]
    text = (root / f"skills/{name}/SKILL.md").read_text()
    assert "\ndisable-model-invocation: true\n" in text
    command = re.search(r"^!`(.+)`$", text, re.MULTILINE)[1]
    rule = re.search(r"^allowed-tools: Bash\((.+) \*\)$", text, re.MULTILINE)[1]
    assert command.startswith(rule)
    command = command.replace("${CLAUDE_PLUGIN_ROOT}", str(root)).replace("$ARGUMENTS", "T1")
    result = subprocess.run(shlex.split(command), capture_output=True, text=True, check=True)
    assert "T1" in result.stdout


def test_a_cancelled_ticket_keeps_its_work_and_the_others_go_on(opened, capsys):
    tickets = [planned("CSV-1.1"), planned("CSV-1.2", "CSV-1.3", after=["T1"])]
    build_ = opened(tickets=tickets)
    build_.write({"half.py": "x = 1\n"})
    decide.main("cancel", "ticket one")
    assert "Nothing was cancelled" in capsys.readouterr().out
    decide.main("cancel", "t1")

    shown = capsys.readouterr().out
    assert "T2 waited for it" in shown
    assert "Not built: CSV-1.1." in shown
    with pytest.raises(StateError, match="Stop"):
        build_.finish()
    assert "T1. A: stopped. You cancelled it." in build.next_steps(*build_.where)
    decide.main("retry", "T1")
    assert os.path.exists(os.path.join(build_.work().folder, "half.py"))


def test_a_ticket_that_is_cancelled_while_it_finishes_is_not_merged(proven, monkeypatch):
    def cancel(*_):
        decide.cancel(*proven.where, "T1")
        return True, ""

    monkeypatch.setattr(run_tests, "run_tests", cancel)
    with pytest.raises(StateError, match="You cancelled it"):
        proven.finish()
    assert not (proven.repo.folder / "csv_file.py").exists()


def test_a_cancelled_build_blocks_nothing_and_starts_again_with_what_is_left(opened, capsys):
    build_ = two(opened)
    build_.write({"a.py": "one = 1\n"}, "T1")
    build_.finish("T1")
    folder = build_.work("T2").folder
    decide.main("cancel", "")

    assert "Not built: CSV-1.2, CSV-1.3." in capsys.readouterr().out
    assert state.load(build_.repo.common_dir)["feature"]["step"] == "spec"
    assert os.path.exists(os.path.join(folder, "test_b.py"))

    again = Build(build_.repo, build_.programs, [planned("CSV-1.2", "CSV-1.3")])
    assert set(again.work().criteria) == {"CSV-1.2", "CSV-1.3"}


# Tickets off


def test_the_criteria_may_be_listed_with_commas(opened, capsys):
    opened(tickets=None)
    helper.main("brief", "T1", "feature", "CSV-1.1,", "CSV-1.3")
    assert " finish T1 feature CSV-1.1 CSV-1.3 <<" in capsys.readouterr().out


def test_helpers_share_the_feature_branch_when_tickets_are_off(opened):
    build_ = opened(tickets=None)
    build_.write({"test_a.py": "import a\ndef test_csv_1_1(): assert a.one == 1\n"})
    build_.red("T1", "CSV-1.1")
    build_.write({"a.py": "one = 1\n"})
    shown = build_.finish("T1", "CSV-1.1", message="✨ feat: a\n\n- a.py, test_a.py")
    assert "Code +1 -0, tests +2 -0" in shown
    assert build_.ticket()["status"] == "building"
    assert "Not built yet: CSV-1.2, CSV-1.3" in build.next_steps(*build_.where)

    with pytest.raises(StateError, match=r"No failing test .* CSV-1\.2"):
        build_.finish("T1", "CSV-1.2", "CSV-1.3", message="")
    build_.write({"test_b.py": "import b\ndef test_csv_1_2(): assert b.one == 1\n"})
    build_.red("T1", "CSV-1.2", "CSV-1.3")
    build_.write({"b.py": "one = 1\n"})
    with pytest.raises(StateError, match="Give the commit message"):  # Not the one before.
        build_.finish("T1", "CSV-1.2", "CSV-1.3", message="")
    build_.finish("T1", "CSV-1.2", "CSV-1.3", message="✨ feat: b\n\n- b.py, test_b.py")
    assert build_.ticket()["status"] == "done"


@pytest.fixture
def shared(opened):
    """A build without tickets, with its tests and code ready to finish."""
    build = opened(tickets=None)
    build.write({"test_lines.py": TESTS})
    build.red()
    build.write({"csv_file.py": CODE})
    return build


NAMED = "✨ feat: lines\n\nTechnical:\n- test_lines.py — tests\n- `csv_file.py` — code"


def test_files_that_the_user_edits_during_a_build_are_not_committed(shared):
    mine = {"first": "my edit", "notes.md": "x", "csv_file.pyi": "x"}
    shared.write(mine)
    shared.repo.git("add", "first")
    with pytest.raises(StateError, match=r"files: first, csv_file\.pyi, notes\.md\."):
        shared.finish(message=NAMED)
    shared.finish(message=NAMED + "\n\nNot mine: first, notes.md, csv_file.pyi")

    shown = shared.repo.git("status", "--porcelain")
    assert shown.split() == ["M", "first", "??", "csv_file.pyi", "??", "notes.md"]
    assert "Not mine" not in shared.repo.git("log", "-1", "--format=%B")


def test_a_commit_that_skipped_its_checks_is_checked_without_tickets_too(shared):
    shared.repo.commit("prek.toml")
    shared.write({"test_lines.py": TESTS, "csv_file.py": CODE})
    shared.repo.git("add", "csv_file.py")
    shared.repo.git("commit", "-q", "--no-verify", "-m", "own")
    shared.programs.program("prek", "echo bad style; exit 1")
    for _ in range(2):  # Also after the rest is committed.
        with pytest.raises(helper.FailedTryError, match="bad style"):
            shared.finish(message=NAMED)
    shared.programs.program("prek")
    shared.finish(message=NAMED)
    assert "--from-ref" in shared.programs.calls("prek")[-1]


def test_a_helper_deletes_only_files_that_git_can_bring_back(shared, monkeypatch, capsys):
    repo = shared.repo
    kept = ("mine.txt", "new.txt", ".hidden", "docs/specs/feature.md", "CHANGELOG.md")
    repo.commit("CHANGELOG.md")
    with state.change(*shared.where) as current:
        current["tickets"]["T1"]["base"] = repo.git("rev-parse", "HEAD")

    def remove(*files):
        monkeypatch.setattr("sys.stdin", io.StringIO("\n".join(files)))
        assert helper.main("remove", "T1", "feature") == 0

    (repo.folder / "pytest.ini").write_text("changed by the user")
    (repo.folder / "new.txt").write_text("not in git")
    outside = repo.folder.parent / "outside"
    outside.write_text("x")
    for file in (*kept[1:], "pytest.ini", "../outside", str(outside), "docs"):
        with pytest.raises(StateError, match="Nothing was deleted"):
            remove("first", file)
    assert (repo.folder / "first").exists()

    assert "remove T1 feature" in helper.brief(shared.work())
    remove(f"{repo.folder}/first")
    assert not (repo.folder / "first").exists()
    assert "first" in capsys.readouterr().out
    message = NAMED + "\n- first — remove it\n\nNot mine: new.txt, pytest.ini"
    shared.finish(message=message)
    assert "first" in repo.git("show", "--format=", "--name-only", "--diff-filter=D", "HEAD")


# Helpers that stop without finishing


def test_a_helper_that_cannot_do_it_stops_the_ticket_at_once(opened, capsys):
    build_ = opened()
    build_.write({"why": "x"})
    assert "stuck T1 feature" in helper.brief(build_.work())
    helper.stop(build_.work(), "The button does not exist.")
    assert "The button does not exist." in build.next_steps(*build_.where)
    assert "/buildmax:retry T1" in build.next_steps(*build_.where)


def test_a_helper_that_ends_without_finishing_counts_as_a_try(opened, capsys):
    build_ = opened()
    for _ in range(3):
        assert helper.main("brief", "T1", "feature") == 0
    assert "Criteria" in capsys.readouterr().out
    assert helper.main("brief", "T1", "feature") == 1
    assert "ended without finishing" in capsys.readouterr().out
    assert "3 tries failed" in build_.ticket()["stopped"]
    decide.main("retry", "T1")
    assert helper.main("brief", "T1", "feature") == 0


def test_with_tickets_each_branch_starts_with_feat_and_each_folder_stays_short(opened):
    tickets = [planned("CSV-1.1"), planned("CSV-1.2", "CSV-1.3")]
    build = opened(tickets=tickets, branch="feat/feature")
    with state.change(*build.where) as current:
        current["tickets"]["T2"]["criteria"] = ["CSV-1.3"]  # Only wording, so no test first.
    build.write({"label.txt": "Download"}, "T2")

    assert build.ticket("T2")["branch"] == "feat/feature-T2"
    folder = branches.ticket_folder(build.repo.common_dir, "feat/feature-T2")
    assert folder.endswith("repo-tickets/feature-T2")
    assert "are on the branch feat/feature." in build.finish("T2")
    assert (build.repo.folder / "label.txt").exists()
