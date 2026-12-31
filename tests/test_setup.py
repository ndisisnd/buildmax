"""Runs setup as Claude Code does: the command that the setup skill names."""

import re
import shlex
import subprocess
from pathlib import Path

import pytest

from buildmax import log

ROOT = Path(__file__).parents[1]
SKILL = (ROOT / "skills/setup/SKILL.md").read_text()
COMMAND = re.search(r"^!`(.+)`$", SKILL, re.MULTILINE).group(1)


def setup(folder):
    args = shlex.split(COMMAND.replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT)))
    result = subprocess.run(args, cwd=folder, check=False, capture_output=True, text=True)
    # Claude Code hides the whole result behind an error when the command fails.
    assert (result.returncode, result.stderr) == (0, "")
    return result.stdout


def files(folder):
    paths = (path for path in folder.rglob("*") if ".git" not in path.parts and path.is_file())
    return {str(path.relative_to(folder)): path.read_bytes() for path in paths}


def test_only_the_user_starts_setup_and_its_command_needs_no_prompt():
    assert "\ndisable-model-invocation: true\n" in SKILL
    assert f"\nallowed-tools: Bash({COMMAND})\n" in SKILL


def test_a_new_repo_without_commits_is_set_up(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)

    output = setup(tmp_path)

    made = files(tmp_path)
    assert sorted(made) == ["CHANGELOG.md", "CLAUDE.md"]
    assert made["CHANGELOG.md"] == (
        b"# Changelog\n\nAll notable changes to this project will be documented here.\n"
    )
    block = made["CLAUDE.md"].decode()
    assert block.startswith("<!-- buildmax -->\n") and block.endswith("<!-- /buildmax -->\n")
    assert "`buildmax:kermit`" in block and "skills/" not in block
    assert "CHANGELOG.md" in output and "CLAUDE.md" in output
    [row] = log.rows(str(tmp_path / ".git"), "main")
    assert (row["action"], row["outcome"]) == ("setup", "passed")


def test_a_second_run_changes_nothing(repo):
    (repo.folder / "AGENTS.md").write_text("# Agents\n")
    setup(repo.folder)
    before = files(repo.folder)

    output = setup(repo.folder)

    assert files(repo.folder) == before
    assert "already set up" in output


def test_what_is_already_there_is_kept(repo):
    kermit = "<!-- kermit -->\nRead `~/.claude/skills/kermit/SKILL.md`.\n<!-- /kermit -->"
    # No final newline, and a marker that is only talked about.
    mine = f"# Mine\nSetup writes <!-- buildmax --> blocks.\n\n{kermit}"
    (repo.folder / "CHANGELOG.md").write_text("my history")
    (repo.folder / "CLAUDE.md").write_text(mine)
    (repo.folder / "AGENTS.md").write_text("")

    setup(repo.folder)

    made = files(repo.folder)
    assert made["CHANGELOG.md"] == b"my history"
    assert made["CLAUDE.md"].decode().startswith(f"{mine}\n\n<!-- buildmax -->\n")
    assert made["AGENTS.md"].startswith(b"<!-- buildmax -->\n")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_only_the_text_between_the_markers_is_replaced(repo, newline):
    before = "# Mine\n\n".replace("\n", newline)
    after = "\n\nAfter, without a final newline".replace("\n", newline)
    old = "<!-- buildmax -->\nold rule\n<!-- /buildmax -->".replace("\n", newline)
    path = repo.folder / "CLAUDE.md"
    path.write_bytes((before + old + after).encode())

    output = setup(repo.folder)

    text = path.read_bytes().decode()
    assert text.startswith(before + "<!-- buildmax -->" + newline)
    assert text.endswith("<!-- /buildmax -->" + after)
    assert "old rule" not in text
    assert text.count("\n") == text.count(newline)
    assert "Updated" in output


@pytest.mark.parametrize(
    "broken",
    [
        b"<!-- buildmax -->\nnever closed\n",
        b"<!-- /buildmax -->\n<!-- buildmax -->\n",
        b"caf\xe9, not UTF-8\n",
    ],
)
def test_a_file_that_cannot_be_changed_safely_stops_everything(repo, broken):
    (repo.folder / "CLAUDE.md").write_text("# Mine\n")
    (repo.folder / "AGENTS.md").write_bytes(broken)
    before = files(repo.folder)

    output = setup(repo.folder)

    assert "stopped" in output and "AGENTS.md" in output
    assert files(repo.folder) == before
    assert log.rows(repo.common_dir, "feature") == []


def test_a_read_only_file_stops_everything(repo):
    (repo.folder / "AGENTS.md").write_text("# Agents\n")
    (repo.folder / "AGENTS.md").chmod(0o444)
    before = files(repo.folder)

    output = setup(repo.folder)

    assert "stopped" in output and "AGENTS.md" in output
    assert files(repo.folder) == before


def test_a_subfolder_of_a_linked_worktree_sets_up_that_worktree(repo, tmp_path):
    worktree = repo.worktree(tmp_path / "linked", "ticket")
    (worktree / "deep").mkdir()

    setup(worktree / "deep")

    assert (worktree / "CLAUDE.md").is_file() and (worktree / "CHANGELOG.md").is_file()
    assert not (repo.folder / "CLAUDE.md").exists()
    assert [row["action"] for row in log.rows(repo.common_dir, "ticket")] == ["setup"]


def test_outside_a_git_repo_nothing_happens(tmp_path):
    output = setup(tmp_path)

    assert "not inside a git repository" in output
    assert list(tmp_path.iterdir()) == []


def test_the_bundled_kermit_is_complete():
    kermit = ROOT / "skills/kermit"
    named = set(re.findall(r"refs/[\w-]+\.md", (kermit / "SKILL.md").read_text()))
    assert named
    for name in named | {"LICENSE.md", "VERSION.md"}:
        assert (kermit / name).is_file(), name
