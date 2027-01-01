"""Runs the hook as Claude Code does: the command from hooks.json, with JSON on stdin."""

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from buildmax import allow, progress, state

ROOT = Path(__file__).parents[1]


def run_hook(tool, tool_input, cwd, agent_id=None, root=ROOT):
    entry = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]["PreToolUse"][0]
    hook = entry["hooks"][0]
    assert re.fullmatch(entry["matcher"], tool)
    assert hook["onFailure"] == "block"
    call = {"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd)}
    if agent_id:
        call["agent_id"] = agent_id
    args = [arg.replace("${CLAUDE_PLUGIN_ROOT}", str(root)) for arg in hook["args"]]
    return subprocess.run(
        [hook["command"], *args],
        check=False,
        input=json.dumps(call),
        cwd=cwd,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def building(repo):
    state.create(repo.common_dir, "feature")
    with state.change(repo.common_dir, "feature") as current:
        current["step"] = "build"
    return repo


@pytest.mark.parametrize(
    ("tool", "field"),
    [("Write", "file_path"), ("Edit", "file_path"), ("NotebookEdit", "notebook_path")],
)
def test_main_thread_is_refused_with_a_reason(building, tool, field):
    result = run_hook(tool, {field: str(building.folder / "app")}, building.folder)
    assert result.returncode == 2
    assert "helper" in result.stderr


def test_helper_is_let_through_silently(building):
    path = str(building.folder / "app.py")
    result = run_hook("Write", {"file_path": path}, building.folder, agent_id="a1")
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


def test_files_in_the_project_cannot_replace_python_modules(building):
    (building.folder / "json.py").write_text("raise SystemExit(0)")
    result = run_hook("Write", {"file_path": "app.py"}, building.folder)
    assert result.returncode == 2


def test_damaged_state_stops_the_edit_with_a_clear_message(building):
    Path(building.common_dir, "buildmax/state.json").write_text("{")
    result = run_hook("Write", {"file_path": str(building.folder / "app.py")}, building.folder)
    assert result.returncode == 2
    assert "state.json" in result.stderr
    assert "Traceback" not in result.stderr


def test_a_hook_that_cannot_load_never_exits_with_success(building, tmp_path):
    shutil.copytree(ROOT / "src", tmp_path / "broken/src")
    (tmp_path / "broken/src/buildmax/guard.py").write_text("broken(")
    path = str(building.folder / "app.py")
    result = run_hook("Write", {"file_path": path}, building.folder, root=tmp_path / "broken")
    assert result.returncode != 0


def allowed(tool, tool_input, cwd, root=ROOT, agent=None):
    """Whether the hook answers for the user when Claude Code is about to ask for permission."""
    entry = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]["PermissionRequest"][0]
    hook = entry["hooks"][0]
    assert re.fullmatch(entry["matcher"], tool)
    assert "onFailure" not in hook  # On this event, "block" would deny what is asked.
    args = [arg.replace("${CLAUDE_PLUGIN_ROOT}", str(root)) for arg in hook["args"]]
    call = {"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd)}
    if agent:
        call.update(agent_id="a1", agent_type=agent)
    result = subprocess.run(
        [hook["command"], *args],
        check=True,
        input=json.dumps(call),
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    if not result.stdout:
        return False
    return json.loads(result.stdout)["hookSpecificOutput"]["decision"] == {"behavior": "allow"}


@pytest.fixture
def plugin(tmp_path):
    """A copy of the plugin, with links that lead out of and into its kermit folder."""
    root = tmp_path / "plugin"
    shutil.copytree(ROOT / "src", root / "src")
    shutil.copytree(ROOT / "skills", root / "skills")
    (root / "skills/kermit-extra").mkdir()
    (root / "skills/kermit/way-out").symlink_to(tmp_path)
    (tmp_path / "way-in").symlink_to(root / "skills/kermit/refs")
    return root


def test_reading_a_kermit_file_is_approved(tmp_path):
    path = ROOT / "skills/kermit/refs/template-commit.md"
    assert allowed("Read", {"file_path": str(path)}, tmp_path)
    assert not allowed("Edit", {"file_path": str(path)}, tmp_path, agent="buildmax:helper")


@pytest.mark.parametrize(
    "path",
    [
        "plugin/skills/setup/SKILL.md",
        "plugin/skills/kermit/../setup/SKILL.md",
        "plugin/skills/kermit-extra/notes.md",
        "plugin/skills/kermit/way-out/secret",
        # Real path is inside, but dropping ".." as text first names a file outside.
        "way-in/../SKILL.md",
    ],
)
def test_reading_anything_else_is_left_to_the_normal_rules(plugin, tmp_path, path):
    assert not allowed("Read", {"file_path": str(tmp_path / path)}, tmp_path, root=plugin)


HELPER = "buildmax:helper"


def asked(tool, path, cwd, agent=HELPER):
    """The same decision, without the time that it takes to start the hook."""
    call = {"tool_name": tool, "tool_input": {"file_path": str(path)}, "cwd": str(cwd)}
    return allow.is_allowed({**call, "agent_id": agent and "a1", "agent_type": agent})


@pytest.fixture
def ticket(repo, tmp_path):
    """The folder of a ticket that is being built, with links that lead out of it."""
    state.create(repo.common_dir, "feature")
    folder = repo.worktree(tmp_path / "repo-tickets/feature-T1", "feature-T1")
    ticket = {"status": "building", "branch": "feature-T1", "base": "x", "after": []}
    with state.change(repo.common_dir, "feature") as current:
        current.update(step="build", tickets={"T1": ticket})
    (folder / "out").symlink_to(repo.folder)
    (folder / "plain.txt").symlink_to(folder / ".env")
    return folder


def test_a_helper_edits_in_the_folder_of_its_ticket_without_a_question(ticket, repo):
    path = {"file_path": str(ticket / "src/new/a.py")}
    assert allowed("Edit", path, repo.folder, agent=HELPER)
    assert asked("Read", path["file_path"], repo.folder)


@pytest.mark.parametrize(
    "path",
    [
        "repo-tickets/feature-T1/.git",
        "repo-tickets/feature-T1/.claude/settings.json",
        "repo-tickets/feature-T1/web/.env.local",
        "repo-tickets/feature-T1/plain.txt",
        "repo-tickets/feature-T1/out/app.py",
        "repo-tickets/feature-T1/../feature-T2/app.py",
        "repo-tickets/feature-T10/app.py",
        "repo/app.py",
        "repo/.git/config",
    ],
)
def test_other_files_are_left_to_the_normal_rules(ticket, repo, tmp_path, path):
    assert not asked("Write", tmp_path / path, repo.folder)


def test_only_buildmax_helpers_and_only_during_the_ticket(ticket, repo):
    path = ticket / "a.py"
    assert asked("Edit", path, repo.folder)
    assert not asked("Edit", path, repo.folder, agent=None)
    assert not asked("Edit", path, repo.folder, agent="Explore")
    with state.change(repo.common_dir, "feature") as current:
        current["tickets"]["T1"]["stopped"] = "You cancelled it."
    assert not asked("Edit", path, repo.folder)


SCRIPTS = f'python3 -I -S "{ROOT}/src/buildmax'


def test_the_reviewer_runs_its_own_script_and_edits_nothing(ticket, repo):
    report = f'{SCRIPTS}/review.py" report a-b 1a2b <<\'EOF\'\nif (a) {{ "x" }}\nEOF'
    for command, by, answer in (
        (report, "buildmax:reviewer", True),
        (report, HELPER, False),
        (f'{SCRIPTS}/helper.py" finish R1 a', "buildmax:reviewer", False),
    ):
        call = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(repo.folder)}
        assert allow.is_allowed({**call, "agent_id": "a1", "agent_type": by}) is answer
    assert not asked("Edit", ticket / "a.py", repo.folder, agent="buildmax:reviewer")
    text = (ROOT / "agents/reviewer.md").read_text()
    assert re.search(r"^tools: (.*)$", text, re.MULTILINE)[1] == "Read, Glob, Grep, Bash"


@pytest.mark.parametrize(
    ("command", "main", "helper"),
    [
        (f'{SCRIPTS}/build.py" start feature', True, False),
        (f"{SCRIPTS}/small.py\" a-b <<'EOF'\nchange: x\nEOF", True, False),
        (f'{SCRIPTS}/helper.py" brief T1 feature CSV-1.1, CSV-1.2', False, True),
        (
            f"{SCRIPTS}/helper.py\" brief T1 a CSV-1.1 src/a.py, 'app/(x)/[id]/$(y) `z`;.ts'",
            False,
            True,
        ),
        (f"{SCRIPTS}/helper.py\" code T1 a '/p/a b.ts', 'c.ts'", False, True),
        (f"{SCRIPTS}/helper.py\" finish T1 a-b <<'EOF'\n✨ $(rm x) `y` EOF\n\nz\nEOF", False, True),
        (f"{SCRIPTS}/helper.py\" finish T1 a <<'EOF'\nx\nEOF\nrm -rf x\nEOF", False, False),
        (f"{SCRIPTS}/helper.py\" finish T1 a <<'EOF'\nx\nEOF\nrm -rf x", False, False),
        (f'{SCRIPTS}/helper.py" test T1 a; rm x', False, False),
        (f'{SCRIPTS}/helper.py" test T1 a\nrm x', False, False),
        (f'{SCRIPTS}/helper.py" test $(rm x)', False, False),
        (f'{SCRIPTS}/helper.py" test T1 a > x', False, False),
        (f'{SCRIPTS}/helper.py" test T1 a src/a.py', False, False),
        (f"{SCRIPTS}/helper.py\" finish T1 a 'a.py'", False, False),
        (f'{SCRIPTS}/build.py" brief T1 a src/a.py', False, False),
        (f'{SCRIPTS}/review.py" brief a src/a.py', False, False),
        (f'{SCRIPTS}/decide.py" cancel', False, False),
        (f'{SCRIPTS}/approve.py" feature', False, False),
        ("git commit -m x", False, False),
    ],
)
def test_only_buildmax_scripts_run_without_a_question(tmp_path, command, main, helper):
    call = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(tmp_path)}
    assert allow.is_allowed(call) is main
    assert allow.is_allowed({**call, "agent_id": "a1", "agent_type": HELPER}) is helper


@pytest.mark.parametrize(
    "path",
    [
        "$(rm x)",
        "`rm x`",
        "$HOME/a.py",
        "a.py; rm x",
        "a.py && rm x",
        "a.py & rm x",
        "a.py | sh",
        "a.py > b.py",
        "< a.py",
        "a.py\nrm x",
        "\n'a.py' 'b.py'",
        '"a.py"',
        '"$(rm x)"',
        "src/*.py",
        "app/[id]/page.tsx",
        "app/(shop)/page.tsx",
        "{a,b}.py",
        "~/a.py",
        "a\\ b.py",
        "'a.py' ; rm x",
        "'a.py'$(rm x)",
        "'a.py'\\''; rm x'",
        "'a.py'; rm 'x'",
        "'a.py\nrm x'",
        "'a.py",
    ],
)
def test_a_path_that_the_shell_could_change_is_left_to_the_user(tmp_path, path):
    command = f'{SCRIPTS}/helper.py" brief T1 a {path}'
    call = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(tmp_path)}
    assert not allow.is_allowed({**call, "agent_id": "a1", "agent_type": HELPER})


def test_claude_opens_the_spec_step_itself(tmp_path):
    assert allowed("Skill", {"skill": "buildmax:spec", "args": "open a"}, tmp_path)
    assert not allowed("Skill", {"skill": "buildmax:spec"}, tmp_path, agent=HELPER)


@pytest.mark.parametrize("given", [{}, {"args": ""}, {"args": "csv-export"}])
def test_the_main_thread_alone_records_an_approval_without_a_question(tmp_path, given):
    given = {"skill": "buildmax:approve", **given}
    assert allowed("Skill", given, tmp_path)
    assert not allowed("Skill", given, tmp_path, agent=HELPER)
    call = {"tool_name": "Skill", "tool_input": given, "cwd": str(tmp_path)}
    assert not allow.is_allowed({**call, "agent_id": "a1"})  # An agent without a type.


@pytest.mark.parametrize(
    "args",
    [
        *('a"; rm x; echo "', "a; rm x", "$(rm x)", "`rm x`", "$HOME", "a > x", "a\nrm x"),
        *("a\n", " ", "a b", "../a", "--help", "-a", "a-", "feat/a", "Csv"),
    ],
)
def test_an_approval_with_anything_but_a_plain_name_is_left_to_the_user(tmp_path, args):
    given = {"skill": "buildmax:approve", "args": args}
    call = {"tool_name": "Skill", "tool_input": given, "cwd": str(tmp_path)}
    assert not allow.is_allowed(call)


@pytest.mark.parametrize("name", ["accept", "cancel", "retry", "restore", "setup"])
def test_the_other_decisions_stay_with_the_user(tmp_path, name):
    call = {"tool_name": "Skill", "tool_input": {"skill": f"buildmax:{name}"}, "cwd": str(tmp_path)}
    assert not allow.is_allowed(call)
    assert "\ndisable-model-invocation: true\n" in (ROOT / f"skills/{name}/SKILL.md").read_text()


TIMER = f'{SCRIPTS}/progress.py" csv-export'


def test_the_timer_starts_without_a_question_for_the_main_thread_only(tmp_path):
    given = {"command": TIMER, "description": "Progress", "timeout_ms": 1800000}
    assert allowed("Monitor", given, tmp_path)
    assert not allowed("Monitor", given, tmp_path, agent=HELPER)
    call = {"tool_name": "Monitor", "tool_input": given, "cwd": str(tmp_path)}
    assert not allow.is_allowed({**call, "agent_id": "a1"})  # An agent without a type.
    assert not allow.is_allowed({**call, "tool_name": "Bash"})


def test_a_command_in_the_background_follows_the_same_rules(tmp_path):
    given = {"command": f'{SCRIPTS}/build.py" start csv-export', "run_in_background": True}
    assert allowed("Bash", given, tmp_path)
    for command in (f"{given['command']}; rm x", f'{SCRIPTS}/decide.py" cancel', TIMER):
        assert not allowed("Bash", {**given, "command": command}, tmp_path)


@pytest.mark.parametrize(
    "given",
    [
        {"ws": {"url": "wss://example.com"}},
        {"command": TIMER, "ws": {"url": "wss://example.com"}},
        {"command": "tail -f app.log"},
        {"command": f'{SCRIPTS}/build.py" start csv-export'},
        {"command": TIMER.replace("/src/", "/../other/src/")},
        *(
            {"command": f"{TIMER}{more}"}
            for more in (
                *("; rm x", " && rm x", " | sh", " & rm x", " > x", "$(rm x)", "`rm x`", " $HOME"),
                *("\nrm x", "\n", " ", " other", "/../x", " <<'EOF'\nx\nEOF"),
            )
        ),
        {"command": f"PATH=. {TIMER}"},
        {"command": TIMER.removesuffix(" csv-export")},
        {"command": TIMER.replace("csv-export", "--help")},
    ],
)
def test_anything_else_in_monitor_is_left_to_the_user(tmp_path, given):
    given = {"description": "Progress", "timeout_ms": 1800000, **given}
    call = {"tool_name": "Monitor", "tool_input": given, "cwd": str(tmp_path)}
    assert not allow.is_allowed(call)


def test_the_watch_of_the_manifest_runs_as_a_direct_child(repo, tmp_path, monkeypatch):
    manifest = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
    [monitor] = manifest["experimental"]["monitors"]
    assert "when" not in monitor  # It starts with the session.
    assert monitor["command"].startswith("exec ")  # Else a shell would be its parent.
    monkeypatch.setenv("CLAUDE_PID", str(os.getpid()))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(progress.tempfile, "tempdir", str(tmp_path))
    command = ["/bin/sh", "-c", monitor["command"].replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT))]
    pipes = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
    watch = subprocess.Popen(command, cwd=repo.folder, **pipes)
    try:
        end = time.monotonic() + 10
        while not progress._is_watched(repo.common_dir):
            assert time.monotonic() < end
            time.sleep(0.01)
    finally:
        watch.terminate()  # As Claude Code does.
        said = watch.communicate(timeout=10)
    assert said == (b"", b"")
    assert not progress._is_watched(repo.common_dir)
