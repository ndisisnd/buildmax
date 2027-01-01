"""Runs the spec and approve scripts as Claude Code does, and checks what makes a spec sound."""

import re
import shlex
import subprocess
from pathlib import Path

import pytest
from conftest import SPEC, read_worktrees

from buildmax import approve, log, progress, spec, state

ROOT = Path(__file__).parents[1]
APPROVE = (ROOT / "skills/approve/SKILL.md").read_text()
COMMAND = re.search(r"^!`(.+)`$", APPROVE, re.MULTILINE).group(1)
CSV_1_1 = next(line for line in SPEC.splitlines() if "CSV-1.1" in line)


def run(folder, command):
    args = shlex.split(command.replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT)))
    result = subprocess.run(args, cwd=folder, check=False, capture_output=True, text=True)
    assert (result.returncode, result.stderr) == (0, "")
    return result.stdout


def run_spec(folder, *args):
    return run(folder, shlex.join(["python3", "-I", "-S", f"{ROOT}/src/buildmax/spec.py", *args]))


def branch(repo):
    return (repo.folder / ".git/HEAD").read_text().strip().split("refs/heads/")[1]


def logged(repo, feature="feature"):
    rows = log.rows(repo.common_dir, feature)
    return [(row["action"], row["outcome"]) for row in rows]


@pytest.fixture
def approved(repo):
    repo.approved_spec()
    return repo


# What makes a spec sound.


def test_a_sound_spec_has_no_problems_and_every_text_is_in_a_part():
    parts, problems, blocking = spec.examine(SPEC, {})
    assert (problems, blocking) == ([], [])
    assert list(parts) == [
        *("title", "objective", "CSV-1", "CSV-1.1", "CSV-1.2", "CSV-1.3"),
        *("out of scope", "open questions"),
    ]
    assert (
        parts["CSV-1.2"] == r"Minor | IF a name has a \| in it THEN THE app SHALL keep it. | unit"
    )


def test_the_filled_in_template_is_sound():
    template = (ROOT / "skills/spec/template.md").read_text()
    text = template.replace("<PREFIX>", "CSV")
    text = re.sub(r"(?m)^Journey: .*", "Journey: none - it has no screen", text)
    _, problems, blocking = spec.examine(re.sub("<[^>]+>", "words", text), {})
    assert problems == []
    assert len(blocking) == 1


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("## Out of scope\n\n- Other file types.\n", "", "`## Out of scope` is missing or empty"),
        ("- Other file types.", "", "`## Out of scope` is missing or empty"),
        ("## Open", "## Notes\n\nMore.\n\n## Open", "Line 27: `## Notes` is not a section"),
        ("Prefix: CSV\n", "", "`Prefix: `"),
        ("Journey: critical\n", "", "Line 5: The objective needs a line `Journey: `"),
        ("Journey: critical", "Journey: none", "Line 5: .*`none - `"),
        ("North star: They have all payments of a month in one file.", "North star:", "North star"),
        ("### CSV-1 Download a month", "### Download a month", "Line 14: "),
        ("I want", "I get", "Line 14: CSV-1 .*I want"),
        ("CSV-1.2", "CSV-1.1", "Line 20: CSV-1.1 is there twice"),
        ("CSV-1.2", "CSV-2.2", "Line 20: The ID `CSV-2.2`"),
        ("| Minor |", "| |", "Line 20: CSV-1.2 needs a severity"),
        ("| Minor |", "| High |", "Line 20: CSV-1.2 needs a severity"),
        ("| unit |", "| |", "Line 20: CSV-1.2 needs a test level"),
        ("| unit |", "|", "Line 20: .*4 columns"),
        ("| unit |", "| none |", "Line 20: CSV-1.2 .*Trivial"),
        (r"\|", "|", r"Line 20: .*4 columns.*`\\\|`"),
        ("SHALL keep", "keeps", "Line 20: CSV-1.2 .*SHALL"),
        ("a bookkeeper who", "<role> who", "Line 7: .*`<role>`"),
        ("  Assumed: this month.\n", "", "Line 29: .*Assumed"),
    ],
)
def test_a_problem_is_named_with_its_line(old, new, reason):
    assert old in SPEC
    _, problems, _ = spec.examine(SPEC.replace(old, new, 1), {})
    assert re.search(reason, "\n".join(problems))


def test_a_requirement_without_criteria_is_a_problem():
    text = SPEC.replace("## Out", "### CSV-2 Print\nAs a user, I want to print, so that.\n\n## Out")
    _, problems, _ = spec.examine(text, {})
    assert problems == ["Line 23: CSV-2 has no criteria."]
    _, problems, _ = spec.examine(re.sub(r"(?s)### .*?(?=## Out)", "", SPEC), {})
    assert problems == ["The section `## Requirements` is missing or empty."]


def test_no_open_questions_is_fine():
    text = SPEC[: SPEC.index("- Q1")] + "- None.\n"
    assert spec.examine(text, {})[1:] == ([], [])


def test_an_approved_id_stays_and_is_never_used_again():
    before = spec.examine(SPEC, {})[0]
    _, problems, _ = spec.examine(SPEC.replace(CSV_1_1 + "\n", ""), before)
    assert len(problems) == 1
    assert re.search("CSV-1.1 .*Retired", problems[0])

    retired = spec.examine(SPEC.replace("| Critical |", "| Retired |"), before)
    assert retired[1] == []
    _, problems, _ = spec.examine(SPEC, retired[0])
    assert problems == ["Line 19: CSV-1.1 was retired. Give the new criterion the next free ID."]


# Opening a feature.


def test_a_new_feature_gets_its_branch_and_loses_no_work(repo):
    repo.git("branch", "-m", "main")
    (repo.folder / "first").write_text("changed")
    (repo.folder / "notes").write_text("new")
    (repo.folder / "sub").mkdir()

    shown = run_spec(repo.folder / "sub", "open", "csv-export")

    assert str(repo.folder / "docs/specs/csv-export.md") in shown
    assert (ROOT / "skills/spec/template.md").read_text() in shown
    assert branch(repo) == "feat/csv-export"
    saved = state.load(repo.common_dir)
    del saved["csv-export"]["progress"]
    entry = {"step": "spec", "tickets": {}, "branch": "feat/csv-export", "main": "main"}
    assert saved == {"csv-export": entry}
    assert (repo.folder / "first").read_text() == "changed"
    assert (repo.folder / "notes").read_text() == "new"
    assert logged(repo, "csv-export") == [("open spec", "passed")]
    assert str(repo.folder / "docs/specs/csv-export.md") == spec.spec_path(
        repo.common_dir, "csv-export"
    )


def test_a_feature_opens_in_a_linked_worktree(repo, tmp_path):
    worktree = repo.worktree(tmp_path / "elsewhere", "other")
    assert str(worktree / "docs/specs/csv.md") in run_spec(worktree, "open", "csv")
    assert branch(repo) == "feature"


def test_a_spec_that_exists_already_is_changed_and_not_written_again(repo):
    repo.write_spec()
    shown = run_spec(repo.folder, "open", "feature")  # Its branch is there too, and in use.
    assert "exists already" in shown
    assert "<PREFIX>" not in shown
    assert list(state.load(repo.common_dir)) == ["feature"]


def test_a_branch_named_feat_stops_the_opening_and_says_why(repo):
    repo.git("branch", "-m", "main")
    repo.git("branch", "feat")
    shown = run_spec(repo.folder, "open", "csv")
    assert "feat/csv was not made" in shown
    assert "refs/heads/feat" in shown  # Git names the branch that is in the way.
    assert branch(repo) == "main"
    assert state.load(repo.common_dir) == {}


def test_a_feature_that_cannot_be_opened_changes_nothing(repo, tmp_path):
    repo.git("branch", "feat/taken")
    assert "feat/taken" in run_spec(repo.folder, "open", "taken")
    assert "small letters" in run_spec(repo.folder, "open", "../CSV")
    assert state.load(repo.common_dir) == {}

    state.create(repo.common_dir, "feature")
    assert "open already" in run_spec(repo.folder, "open", "feature")
    assert "main branch" in run_spec(repo.folder, "open", "csv")
    assert branch(repo) == "feature"
    assert list(state.load(repo.common_dir)) == ["feature"]

    empty = tmp_path / "empty"
    empty.mkdir()
    assert "git repository" in run_spec(empty, "open", "csv")
    subprocess.run(["git", "init", "-q", "-b", "main", str(empty)], check=True)
    assert "no commits" in run_spec(empty, "open", "csv")
    assert (empty / ".git/HEAD").read_text() == "ref: refs/heads/main\n"


WORKTREES = spec.worktrees


def test_the_folder_of_each_branch_is_what_git_says(repo, tmp_path):
    folder = repo.worktree(tmp_path / "a", "a/b")
    repo.git("worktree", "lock", "--reason", "initializing", str(folder))
    repo.git("worktree", "add", "-q", "--detach", str(tmp_path / "c"))
    real = WORKTREES(repo.common_dir)
    assert "locked initializing" in real["a/b"]
    quick = read_worktrees(repo.common_dir)
    assert set(quick) == set(real) == {"feature", "a/b"}
    assert all(set(quick[branch]) <= set(real[branch]) for branch in real)


# Checking and approving.


def test_a_check_shows_the_problems_or_what_waits_for_the_user(repo):
    state.create(repo.common_dir, "feature")
    assert "no spec" in run_spec(repo.folder, "check")
    repo.write_spec(SPEC.replace("| Minor |", "| |"))
    assert "Line 20: CSV-1.2 needs a severity" in run_spec(repo.folder, "check")
    repo.write_spec()
    assert "- Critical: CSV-1.1\n" in run_spec(repo.folder, "check")
    assert logged(repo) == [("check spec", "failed"), ("check spec", "passed")]
    assert "approved" not in state.load(repo.common_dir)["feature"]


def test_two_specs_cannot_share_a_prefix(repo):
    state.create(repo.common_dir, "feature")
    repo.write_spec()
    (repo.folder / "docs/specs/other.md").write_text("Prefix: CSV\n")
    assert "other.md" in run_spec(repo.folder, "check")


def test_claude_can_start_the_approval_and_its_command_needs_no_prompt():
    assert "disable-model-invocation" not in APPROVE  # A yes in the user's own words is enough.
    script = COMMAND.rsplit(" ", 1)[0]
    assert f'{script} "$ARGUMENTS"' == COMMAND
    assert f"\nallowed-tools: Bash({script} *)\n" in APPROVE
    step = (ROOT / "skills/spec/SKILL.md").read_text()
    assert "`buildmax:approve`" in step
    assert "approve.py" not in step  # Both ways go through the skill.


def test_the_user_approves_the_spec_and_later_only_what_changed(repo, tmp_path):
    state.create(repo.common_dir, "feature")
    repo.write_spec()
    # From another worktree: with one feature open, nothing asks for its name.
    other = repo.worktree(tmp_path / "elsewhere", "other")
    shown = run(other, COMMAND.replace("$ARGUMENTS", ""))
    assert "- Critical: CSV-1.1\n- Minor: CSV-1.2\n- Trivial: CSV-1.3\n" in shown
    assert spec.check(repo.common_dir, "feature").waiting == []

    changed = SPEC.replace("every payment", "each payment").replace("Other file", "All other file")
    added = "| CSV-1.4 | Major | WHEN it is empty THE app SHALL say so. | unit |\n"
    repo.write_spec(changed.replace("\n## Out", added + "\n## Out"))
    waiting = ["CSV-1.1", "CSV-1.4", "out of scope"]
    assert spec.check(repo.common_dir, "feature").waiting == waiting

    shown = run(repo.folder, COMMAND.replace("$ARGUMENTS", "feature"))
    assert ":\n- Critical: CSV-1.1\n- Major: CSV-1.4\n- Text: out of scope\n\n" in shown
    assert spec.check(repo.common_dir, "feature").waiting == []
    rows = log.rows(repo.common_dir, "feature")
    assert logged(repo) == [("approve spec", "passed")] * 2
    assert rows[1]["parts"] == waiting


def test_an_approval_commits_the_spec_and_nothing_else(repo):
    state.create(repo.common_dir, "feature")
    repo.write_spec()
    (repo.folder / "mine").write_text("half done")
    repo.git("add", "mine")
    approve.approve(repo.common_dir, "feature")
    assert repo.git("show", "--name-only", "--format=%s") == (
        "📝 docs(spec): approve feature\n\ndocs/specs/feature.md"
    )
    assert repo.git("status", "--porcelain") == "A  mine"


def test_layout_is_no_change(approved):
    text = SPEC.replace(" | ", "   |  ").replace("\n\n", "\n\n\n").replace("---|", ":-----|")
    approved.write_spec("\ufeff" + text.replace("payment.", "payment.  ").replace("\n", "\r\n"))
    assert spec.check(approved.common_dir, "feature")[2:] == ([], [], [])


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [("| unit |", "| |", "test level"), ("Assumed: this month.", "Blocking.", "Which month")],
)
def test_a_spec_with_problems_or_a_blocking_question_is_not_approved(repo, old, new, reason):
    state.create(repo.common_dir, "feature")
    repo.write_spec(SPEC.replace(old, new))
    assert reason in run(repo.folder, COMMAND.replace("$ARGUMENTS", ""))
    assert state.load(repo.common_dir)["feature"] == {"step": "spec", "tickets": {}}
    assert logged(repo) == [("approve spec", "failed")]


def test_a_feature_whose_branch_is_not_checked_out_is_not_guessed(approved):
    approved.git("switch", "-q", "-c", "main")
    with pytest.raises(state.StateError, match="git switch feature"):
        spec.check(approved.common_dir, "feature")


def test_approving_twice_adds_nothing(approved):
    assert approve.approve(approved.common_dir, "feature") == (
        "Nothing to approve: you have approved this spec, and it did not change since."
    )
    assert logged(approved) == [("approve spec", "passed")]


# The progress


def test_a_spec_shows_a_block_when_it_opens_when_it_waits_and_when_it_is_sound(repo):
    repo.git("branch", "-m", "main")
    shown = run_spec(repo.folder, "open", "feature")
    assert shown.index("progress.py") < shown.index("Opened feature.")
    assert shown.startswith("Show the user this block first")  # More work follows in this turn.
    assert shown.index("  33%\nSpec: feature, 0 min") < shown.index("progress.py")
    repo.write_spec(SPEC.replace("| Minor |", "| |"))
    assert "%" not in run_spec(repo.folder, "check")  # It goes on, so the timer shows the next one.
    repo.write_spec(SPEC.replace("Assumed: this month.", "Blocking."))
    assert "Now: buildmax waits for your answers." in run_spec(repo.folder, "check")
    repo.write_spec()
    assert "  100%\nSpec: feature, 0 min" in run_spec(repo.folder, "check")
    with state.change(repo.common_dir, "feature") as current:
        current.update(step="build", approved={})
    assert "%" not in run_spec(repo.folder, "check")  # A spec that changes ends no build.


def test_a_spec_opens_and_is_checked_without_its_progress(repo, monkeypatch, capsys):
    repo.git("branch", "-m", "main")
    monkeypatch.chdir(repo.folder)
    monkeypatch.setattr(progress, "change", lambda *_: 1 / 0)
    spec.main("open", "feature")
    repo.write_spec()
    spec.main("check")
    shown = capsys.readouterr().out
    assert shown.startswith("Opened feature.")
    assert "is sound" in shown
