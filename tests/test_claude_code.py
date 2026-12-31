"""Runs the hook as Claude Code does: the command from hooks.json, with JSON on stdin."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from buildmax import state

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


def ask_to_read(path, cwd, root=ROOT):
    """The hook's decision when Claude Code is about to ask permission to read `path`."""
    entry = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]["PermissionRequest"][0]
    hook = entry["hooks"][0]
    assert entry["matcher"] == "Read"
    assert "onFailure" not in hook  # On this event, "block" would deny the read.
    args = [arg.replace("${CLAUDE_PLUGIN_ROOT}", str(root)) for arg in hook["args"]]
    call = {"tool_name": "Read", "tool_input": {"file_path": str(path)}, "cwd": str(cwd)}
    result = subprocess.run(
        [hook["command"], *args],
        check=True,
        input=json.dumps(call),
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    if not result.stdout:
        return None
    return json.loads(result.stdout)["hookSpecificOutput"]["decision"]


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
    assert ask_to_read(path, tmp_path) == {"behavior": "allow"}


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
    assert ask_to_read(tmp_path / path, tmp_path, root=plugin) is None
