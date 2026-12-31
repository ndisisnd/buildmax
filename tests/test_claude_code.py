"""Runs the hook as Claude Code does: the command from hooks.json, with JSON on stdin."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from buildmax import build, state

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
    build.start_build(repo.common_dir, "feature", ["T1"])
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
