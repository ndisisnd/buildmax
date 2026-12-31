"""Runs setup as Claude Code does: the command that the setup skill names."""

import json
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from buildmax import log

ROOT = Path(__file__).parents[1]
SKILL = (ROOT / "skills/setup/SKILL.md").read_text()
COMMAND = re.search(r"^!`(.+)`$", SKILL, re.MULTILINE).group(1)


COOK = """
import pathlib, sys
here = pathlib.Path(__file__).parent
with open(here / "calls", "a") as calls:
    print(*sys.argv[1:], file=calls)
print((here / "answer").read_text())
"""


class Computer:
    """The home folder and the programs that setup finds: stand-ins that only note their calls."""

    def __init__(self, folder):
        self.bin = folder / "bin"
        self.bin.mkdir()
        self.cook = folder / ".claude/skills/cook/scripts"
        self.cook.mkdir(parents=True)
        (self.cook / "cook_stack.py").write_text(COOK)
        self.cook_answers(status="already")
        for name in ("prek", "gitleaks", "osv-scanner", "npm"):
            self.program(name)
        self.program("brew", 'shift; for name; do /bin/cp "$0" "${0%/*}/$name"; done')

    def program(self, name, script=""):
        path = self.bin / name
        path.write_text(f'#!/bin/sh\necho "$@" >> "$0.calls"\n{script}\n')
        path.chmod(0o755)

    def calls(self, name):
        path = self.cook / "calls" if name == "cook" else self.bin / f"{name}.calls"
        return path.read_text().splitlines() if path.exists() else []

    def cook_answers(self, **answer):
        (self.cook / "answer").write_text(json.dumps(answer))


@pytest.fixture(autouse=True)
def computer(tmp_path_factory, monkeypatch):
    folder = tmp_path_factory.mktemp("computer")
    made = Computer(folder)
    for name in ("git", "python3"):
        (made.bin / name).write_text(f'#!/bin/sh\nexec "{shutil.which(name)}" "$@"\n')
        (made.bin / name).chmod(0o755)
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("PATH", str(made.bin))
    return made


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


def row(piece, choice, recommended, yours=None):
    return {"piece": piece, "choice": choice, "recommendLabel": recommended, "yours": yours}


def applied(stack, *rows, **more):
    """What cook answers after it set up a project with one part."""
    parts = [{"root": ".", "cookStack": stack, "rows": rows}]
    answer = {"status": "applied", "installed": True, "stack": stack, "packageManager": "npm"}
    return {**answer, "rows": {"parts": parts}, **more}


ESLINT = row("lint", "ADD", "ESLint")


def last_outcome(repo):
    return log.rows(repo.common_dir, "feature")[-1]["outcome"]


def test_a_web_project_gets_the_recommended_tools_and_biome_as_formatter_only(repo, computer):
    (repo.folder / "package.json").write_text("{}")
    computer.cook_answers(
        **applied("web", ESLINT, row("tests", "KEEP", "Vitest", "jest"), row("skill", "ADD", "x"))
    )

    output = setup(repo.folder)

    assert computer.calls("cook") == [
        f"setup --apply --off hook.pre,hook.post,hook.stop --json --project {repo.folder}"
    ]
    assert computer.calls("npm") == ["add -D @biomejs/biome"]
    config = json.loads((repo.folder / "biome.json").read_text())
    assert config["linter"] == {"enabled": False}
    assert "- Tools for web: added ESLint, Biome (formatter only); kept your jest\n" in output
    assert computer.calls("brew") == []
    assert last_outcome(repo) == "passed"


@pytest.mark.parametrize(
    ("package", "answer"),
    [
        ("{}", applied("web", ESLINT, row("format", "KEEP", "-", "prettier"))),
        ('{"devDependencies": {"prettier": "^3"}}', applied("web", ESLINT)),
        ("{}", applied("python", row("lint", "ADD", "Ruff"))),
    ],
)
def test_a_project_with_a_formatter_gets_no_biome(repo, computer, package, answer):
    (repo.folder / "package.json").write_text(package)
    computer.cook_answers(**answer)

    setup(repo.folder)

    assert computer.calls("npm") == []
    assert not (repo.folder / "biome.json").exists()


def test_each_part_of_a_repo_is_handled_in_its_own_folder(repo, computer):
    for name in ("web", "api", "docs"):
        (repo.folder / name).mkdir()
    (repo.folder / "web/package.json").write_text("{}")
    computer.program("pnpm", 'echo "$PWD" >> "$0.calls"')
    computer.cook_answers(
        status="applied",
        installed=True,
        parts=[
            {"root": "web", "stack": "web", "packageManager": "pnpm"},
            {"root": "api", "stack": "python", "packageManager": "uv"},
            {"root": "docs", "source": "skip", "reason": "no checks found"},
        ],
        rows={
            "parts": [
                {"root": "web", "cookStack": "web", "rows": [ESLINT]},
                {
                    "root": "api",
                    "cookStack": None,
                    "kind": "python",
                    "rows": [row("lint", "ADD", "Ruff")],
                },
            ]
        },
    )

    output = setup(repo.folder)

    assert computer.calls("pnpm") == ["add -D @biomejs/biome", str(repo.folder / "web")]
    assert (repo.folder / "web/biome.json").is_file()
    assert "Tools for web/ (web): added ESLint, Biome" in output
    assert "Tools for api/ (python): added Ruff" in output
    assert "docs/: no checks found" in output


@pytest.mark.parametrize("fails", ["cook", "biome"])
def test_a_failed_install_is_undone_so_that_the_next_run_tries_again(repo, computer, fails):
    (repo.folder / "package.json").write_text("{}")
    failed = {"installed": False, "installError": "no network\nmore"} if fails == "cook" else {}
    computer.cook_answers(**applied("web", ESLINT, **failed))
    computer.program("npm", "exit 1")

    output = setup(repo.folder)

    assert computer.calls("cook")[1:] == [f"remove --apply --json --project {repo.folder}"]
    assert not (repo.folder / "biome.json").exists()
    assert "Not done: " in output and "Tools for" not in output
    assert last_outcome(repo) == "failed"


@pytest.mark.parametrize(
    ("answer", "shown"),
    [
        (
            {"message": ["No lockfile found, so cook cannot tell which package manager."]},
            "npm install",
        ),
        (
            {
                "message": [
                    "This matches several stacks (python, web).",
                    "Run again with --stack web.",
                ]
            },
            "cook_stack.py setup --apply --off",
        ),
        ({"message": "Heph already set this project up."}, "Heph"),
        ({"blockers": ["uv is not installed."]}, "uv is not installed."),
    ],
)
def test_what_cook_cannot_do_is_shown_and_the_rest_goes_on(repo, computer, answer, shown):
    computer.cook_answers(status="decision", **answer)

    output = setup(repo.folder)

    assert "Not done: " in output and shown in output
    assert (repo.folder / "CLAUDE.md").is_file()
    [row] = log.rows(repo.common_dir, "feature")
    assert row["outcome"] == "failed" and shown in row["detail"]


def test_a_project_without_code_is_told_to_come_back(repo, computer):
    first = "No cook stack matches this folder, and cook found no checks to build one from."
    computer.cook_answers(status="decision", message=[first, "Run again with --stack web."])

    output = setup(repo.folder)

    assert "once there is code" in output and "--stack" not in output
    assert last_outcome(repo) == "passed"


@pytest.mark.parametrize(
    ("script", "shown"),
    [(None, "cook is not installed"), ("raise SystemExit('Error: broken')", "Error: broken")],
)
def test_without_a_working_cook_the_rest_goes_on(repo, computer, script, shown):
    path = computer.cook / "cook_stack.py"
    path.write_text(script) if script else path.unlink()

    output = setup(repo.folder)

    assert "Not done: " in output and shown in output
    assert (repo.folder / "CLAUDE.md").is_file()
    assert last_outcome(repo) == "failed"


def test_only_missing_programs_are_installed(repo, computer):
    (computer.bin / "prek").unlink()
    (computer.bin / "osv-scanner").unlink()

    output = setup(repo.folder)

    assert computer.calls("brew") == ["install prek osv-scanner"]
    assert "- Installed prek\n- Installed osv-scanner\n" in output and "gitleaks" not in output
    assert last_outcome(repo) == "passed"


@pytest.mark.parametrize("brew", ["fails", "missing"])
def test_a_program_that_cannot_be_installed_is_named(repo, computer, brew):
    (computer.bin / "gitleaks").unlink()
    computer.program("brew", "exit 1")
    if brew == "missing":
        (computer.bin / "brew").unlink()

    output = setup(repo.folder)

    assert "Not done: gitleaks" in output and "`brew install gitleaks`" in output
    assert "prek" not in output
    assert last_outcome(repo) == "failed"


def test_the_bundled_kermit_is_complete():
    kermit = ROOT / "skills/kermit"
    named = set(re.findall(r"refs/[\w-]+\.md", (kermit / "SKILL.md").read_text()))
    assert named
    for name in named | {"LICENSE.md", "VERSION.md"}:
        assert (kermit / name).is_file(), name
