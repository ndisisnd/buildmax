"""What comes after the review: the acceptance tests, the testing guide, the preview, the results."""

import json
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import GUIDE, SERVES, SMALL, TESTS, VITE, App

from buildmax import accept, build, decide, helper, log, preview, progress, review, show, state
from buildmax.state import StateError

SPEC = SMALL.replace("| Minor |", "| Major |").replace(
    "\n## Out of scope",
    "\n### CSV-2 Sort\nAs a bookkeeper, I want order.\n\n"
    "| CSV-2.1 | Major | THE app SHALL sort by date. | unit |\n\n## Out of scope",
)
TWO = f"{GUIDE}\ndo: Look at the names.\nsee: Each name is whole.\ncovers: CSV-1.2, CSV-2.1\n"


running = show.is_running


# The acceptance tests


def test_a_criterion_without_a_passing_test_is_repaired_before_the_preview(make):
    app = make(
        SPEC, {"test_a.py": "def test_csv_1_1_a(): assert False\ndef test_csv_1_2(): pass\n"}
    )
    shown = app.next()
    assert "brief R1 feature" in shown
    brief = helper.brief(app.build.work("R1"))
    assert "CSV-1.1: its test fails" in brief
    assert "CSV-2.1: no test has this ID" in brief
    [row] = app.build.rows("acceptance tests")
    assert row["outcome"] == "failed"
    assert row["detail"] == (
        "CSV-1.1 failed; CSV-1.2 passed; CSV-1.3 not tested; CSV-2.1 without a test"
    )


def test_only_the_tests_of_the_spec_run_and_a_pass_is_reused(app):
    assert "covers: " in app.next()  # Also with test_other, which fails.
    app.next()
    outcomes = [row["outcome"] for row in app.build.rows("acceptance tests")]
    assert outcomes == ["passed", "reused"]


def test_a_test_that_passes_the_second_time_is_flaky_and_not_reused(make, monkeypatch):
    monkeypatch.setenv("SEEN", "")
    text = (
        "import os\ndef test_csv_1_1():\n    old = os.environ['SEEN']; os.environ['SEEN'] = '1'\n"
    )
    app = make(tests={"test_a.py": f"{text}    assert old\ndef test_csv_1_2(): pass\n"})
    app.next()
    app.next()
    first, second = app.build.rows("acceptance tests")
    assert (first["outcome"], "flaky: test_a > test_csv_1_1" in first["detail"]) == ("flaky", True)
    assert second["outcome"] == "passed"


def test_the_user_can_accept_a_criterion_whose_test_fails(make, capsys):
    app = make(tests={"test_a.py": "def test_csv_1_1(): pass\n"})
    app.next()
    decide.main("cancel", "ACC-1.1 we test it by hand")
    assert "covers: " in app.next()


# The steps


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (GUIDE, "No step covers CSV-1.2, CSV-2.1"),
        (TWO + "\ndo: Look.\ncovers: CSV-1.1\n", "CSV-1.1` needs do and see"),
        (TWO + "\ntested: CSV-1.2\n", "CSV-1.2` needs why"),
        (TWO + "\ndo: Look.\nsee: It.\ncovers: CSV-9.1\n", "CSV-9.1 is not in the spec"),
    ],
)
def test_the_steps_must_cover_every_critical_and_major_criterion(make, text, reason):
    app = make(SPEC, {"test_a.py": TESTS["test_a.py"] + "def test_csv_2_1(): pass\n"})
    assert "Together they cover: CSV-1.1, CSV-1.2, CSV-2.1" in app.next()
    with pytest.raises(StateError, match=reason):
        app.guide(text)
    assert "preview" not in app.saved()


def test_what_a_person_cannot_see_is_shown_as_checked_by_tests(make):
    app = make(SPEC, {"test_a.py": TESTS["test_a.py"] + "def test_csv_2_1(): pass\n"})
    app.guide(f"{GUIDE}\ntested: CSV-1.2, CSV-2.1\nwhy: It is about odd names.\n")
    assert app.data()["tested"] == [{"covers": "CSV-1.2, CSV-2.1", "why": "It is about odd names."}]


# The preview on this computer


def test_the_app_runs_with_the_guide_in_its_page_and_nothing_of_it_in_the_project(app):
    (app.repo.folder / ".env.local").write_text("VITE_NAME=x")
    shown = app.guide()
    url = app.shown()["url"]
    assert re.fullmatch(r"http://localhost:\d+/shop/", url)
    assert url in shown
    assert app.opened == [url]
    assert running(app.shown()["process"])
    assert '<script defer src="/shop/buildmax-guide.js"></script>' in app.page("index.html")
    assert app.data()["steps"][0]["see"] == 'A file with "</script>" in its name.'
    assert (Path(app.shown()["folder"]) / "app/.env.local").exists()
    assert not (app.repo.folder / "dist").exists()
    assert app.repo.git("status", "--porcelain") == ""
    [row] = app.build.rows("open preview")
    assert (row["outcome"], row["detail"]) == ("passed", url)


def test_the_guide_is_also_on_the_inner_pages_of_an_app_at_the_root(app):
    app.build.programs.program("npm", VITE.replace("/shop/", "/"))
    app.guide()
    assert '<script defer src="/buildmax-guide.js"></script>' in app.page("index.html")


def test_a_preview_that_is_open_stays_and_one_that_died_opens_again_at_its_address(app):
    app.guide()
    first = app.shown()
    assert first["url"] in app.next()
    assert app.shown() == first
    os.killpg(first["process"][0], signal.SIGKILL)
    app.next()
    assert app.shown()["url"] == first["url"]
    assert running(app.shown()["process"])
    assert not os.path.exists(first["folder"])


def test_a_port_that_is_taken_is_not_used(app):
    count = f'[ -e "$HOME/again" ] || {{ touch "$HOME/again"; exit 1; }}\n{SERVES}'
    os.environ["HOME"], home = str(app.repo.folder.parent), os.environ["HOME"]
    app.build.programs.program("vite", count)
    app.guide()
    os.environ["HOME"] = home
    first, second = (call.split()[4] for call in app.build.programs.calls("vite"))
    assert first != second
    assert app.shown()["url"] == f"http://localhost:{second}/shop/"


def test_an_app_that_cannot_be_built_goes_back_to_the_build(app):
    app.build.programs.program("npm", "echo 'main.ts: error TS2322'; exit 2")
    assert "brief R1 feature" in app.guide()
    assert "error TS2322" in helper.brief(app.build.work("R1"))


def test_files_that_are_not_committed_stop_the_preview(app):
    (app.repo.folder / "notes.txt").write_text("x")
    with pytest.raises(StateError, match=r"notes\.txt"):
        app.guide()


def test_a_process_that_is_not_its_own_is_never_stopped(app):
    app.guide()
    other = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        real = app.shown()["process"]
        with state.change(*app.where) as current:
            current["preview"]["process"] = [other.pid, "an earlier start"]
        show.close(*app.where)
        assert other.poll() is None
    finally:
        other.kill()
        os.killpg(real[0], signal.SIGKILL)


def test_a_cancelled_build_stops_the_preview(app):
    app.guide()
    process, folder = app.shown()["process"], app.shown()["folder"]
    decide.main("cancel", "")
    assert not running(process)
    assert not os.path.exists(folder)


# The preview online


def vercel(app, **answers):
    """Connect the project to Vercel, with a stand-in for its tool."""
    (app.repo.folder / ".vercel").mkdir()
    (app.repo.folder / ".vercel/project.json").write_text("{}")
    says = {
        "list": """echo '{"deployments": [{"id": "x"}]}'""",
        # As the real one, it links the pages from the folder of the app's own build.
        "build": f"{VITE}; mkdir -p .vercel/output; cp -Rl dist .vercel/output/static",
        "deploy": 'cp -R .vercel/output/static "$0.sent"; '
        """echo '{"id": "x", "url": "https://shop-1.vercel.app", "target": null}'""",
        **answers,
    }
    cases = "\n".join(f"{name}) {script} ;;" for name, script in says.items())
    app.build.programs.program("vercel", f'case "$1" in\n{cases}\nesac')


def test_a_project_on_vercel_gets_its_preview_there_and_never_live(app):
    vercel(app)
    shown = app.guide()
    assert "https://shop-1.vercel.app" in shown
    assert "log in" in shown
    assert app.shown()["process"] is None
    calls = app.build.programs.calls("vercel")
    assert not any("--prod" in call.split() for call in calls)
    assert calls[-1].startswith("deploy --prebuilt --target=preview")
    assert (app.build.programs.bin / "vercel.sent/buildmax-guide.js").exists()
    page = (app.build.programs.bin / "vercel.sent/index.html").read_text()
    assert page.count("buildmax-guide.js") == 1
    assert not (app.repo.folder / ".vercel/output").exists()
    assert not os.path.exists(app.shown()["folder"])


OLD_TOOL = """if grep -q nodeVersion .vercel/project.json; then
echo 'Error: Found invalid or discontinued Node.js Version: "26.x".' >&2; exit 1; fi"""


def test_an_older_tool_that_does_not_know_the_newest_node_can_still_show_a_preview(app):
    vercel(
        app,
        pull="""echo '{"projectId": "prj_1", "settings": {"nodeVersion": "26.x"}}' > .vercel/project.json""",
        build=f"{OLD_TOOL}\n{VITE}; mkdir -p .vercel/output; cp -Rl dist .vercel/output/static",
    )
    assert "https://shop-1.vercel.app" in app.guide()


@pytest.mark.parametrize(
    ("answers", "reason"),
    [
        ({"pull": "echo 'Error: run vercel login SECRET'; exit 1"}, "`vercel login`"),
        ({"list": """echo '{"deployments": []}'"""}, "live version"),
        ({"deploy": "echo SECRET; exit 1"}, "`vercel deploy"),
    ],
)
def test_when_vercel_cannot_the_reason_is_said_and_the_preview_opens_here(app, answers, reason):
    vercel(app, **answers)
    shown = app.guide()
    assert reason in shown
    assert "SECRET" not in shown
    assert "http://localhost:" in shown


def test_a_project_on_cloudflare_gets_an_isolated_preview(app):
    app.commit(wrangler__jsonc='{"name": "shop", "previews": {}}')
    lines = (
        '{"type": "wrangler-session", "version": 1, "wrangler_version": "4.177.0"}\n'
        '{"type": "preview", "version": 1, "preview_urls": ["https://feature-shop.me.workers.dev"],'
        ' "deployment_urls": ["https://1-shop.me.workers.dev"]}'
    )
    app.build.programs.program(
        "wrangler",
        f"""cat dist/index.html > "$0.sent"; echo '{lines}' > "$WRANGLER_OUTPUT_FILE_PATH\"""",
    )
    review.report(*app.where, app.repo.git("rev-parse", "HEAD"), "none")
    shown = app.guide()
    assert "https://1-shop.me.workers.dev" in shown
    assert "Anyone with the link" in shown
    assert app.build.programs.calls("wrangler") == ["preview --name feature"]
    assert "buildmax-guide.js" in (app.build.programs.bin / "wrangler.sent").read_text()


def test_a_preview_on_cloudflare_without_an_address_opens_here(app):
    app.commit(wrangler__jsonc='{"name": "shop", "previews": {}}')
    line = '{"type": "preview", "version": 1, "deployment_urls": []}'  # With preview_urls off.
    app.build.programs.program("wrangler", f"echo '{line}' > \"$WRANGLER_OUTPUT_FILE_PATH\"")
    review.report(*app.where, app.repo.git("rev-parse", "HEAD"), "none")
    assert "http://localhost:" in app.guide()


# Tools


def test_a_python_tool_is_installed_in_a_throwaway_folder(opened, monkeypatch, tmp_path):
    monkeypatch.setattr(show.webbrowser, "open", lambda _: None)
    monkeypatch.setattr(show.tempfile, "tempdir", str(tmp_path))
    app = App(opened(SMALL, None), [])
    app.build.programs.program(
        "uv", 'mkdir -p "$UV_TOOL_BIN_DIR"; [ "$1" != tool ] || touch "$UV_TOOL_BIN_DIR/shop"'
    )
    app.commit(pyproject__toml='[project]\nname = "shop"\n[project.scripts]\nshop = "shop:main"\n')
    app.commit(test_a__py=TESTS["test_a.py"])
    app.reviewed()
    app.guide()
    page = Path(app.shown()["folder"]) / "guide/buildmax-guide.js"
    assert app.shown()["url"] == page.with_name("index.html").as_uri()
    assert (Path(app.shown()["folder"]) / "bin/shop").exists()
    assert "export PATH=" in page.read_text()
    assert app.shown()["process"] is None


# The results


def test_all_steps_passed_is_accepted_and_stops_the_preview(sound):
    app = sound
    app.guide()
    process = app.shown()["process"]
    shown = app.paste('passed: Press Download.\n  Comment: `rm x` is "nice"')
    assert "accepted" in shown
    assert not running(process)
    [row] = app.build.rows("accept preview")
    assert row["outcome"] == "passed"
    assert row["commit"] == app.repo.git("rev-parse", "HEAD")
    assert '`rm x` is "nice"' in row["detail"]
    assert "changelog entry" in app.next()
    assert "already" in app.paste("FAILED")


def test_a_step_without_a_mark_is_not_a_pass(make):
    app = make(SPEC, {"test_a.py": TESTS["test_a.py"] + "def test_csv_2_1(): pass\n"})
    app.guide(TWO)
    assert "Not checked: step 2" in app.paste("passed", "not checked")
    assert app.shown()["outcome"] is None
    assert running(app.shown()["process"])
    assert "accepted" in app.paste("not checked", "passed")


def test_a_failed_step_is_repaired_and_only_what_it_affects_is_checked_again(make):
    app = make(SPEC, {"test_a.py": TESTS["test_a.py"] + "def test_csv_2_1(): pass\n"})
    split = TWO.replace("covers: CSV-1.2, CSV-2.1", "covers: CSV-1.2")
    app.guide(f"{split}\ndo: Sort.\nsee: Order.\ncovers: CSV-2.1\n")
    shown = app.paste(
        "passed: Press Download.", "passed: Look", "FAILED: Sort.\n  Comment: No $(x)"
    )
    assert f"{build.SCRIPT} start feature`" in shown  # A skill would need the user's permission.
    assert not running(app.shown()["process"])

    assert "brief R1 feature" in app.next()
    brief = helper.brief(app.build.work("R1"))
    assert "Sort. They should see: Order. They say: No $(x)" in brief
    assert "CSV-2.1" in brief
    app.build.write({"shop.py": "ORDER = 1\n"}, "R1")
    app.build.finish("R1", message="🐛 fix: order\n\n- shop.py")

    review.report(*app.where, app.repo.git("rev-parse", "HEAD"), "none")
    app.next()
    assert [step["before"] for step in app.data()["steps"]] == [True, True, False]
    assert app.data()["steps"][2]["said"] == "No $(x)"
    assert "accepted" in app.paste("passed before", "passed before", "passed")


def test_an_unexplained_change_after_acceptance_asks_for_every_step_again(sound):
    app = sound
    app.guide()
    app.paste("passed")
    app.commit(README__md="words")
    assert "changelog entry" in app.next()
    app.commit(shop__py="NEW = 1\n")
    review.report(*app.where, app.repo.git("rev-parse", "HEAD"), "none")
    app.next()
    assert app.data()["steps"][0]["before"] is False


def test_results_of_an_older_preview_are_refused(app):
    app.guide()
    assert "older preview" in app.paste("passed", commit="0" * 12)
    assert app.shown()["outcome"] is None


def test_what_the_user_says_in_the_chat_goes_to_the_build_too(app):
    app.guide()
    preview.take_trouble(*app.where, "The file is empty, CSV-1.1")
    assert app.shown()["outcome"] == "failed"
    assert "brief R1 feature" in app.next()
    assert "The file is empty" in helper.brief(app.build.work("R1"))


@pytest.mark.parametrize(
    "prompt",
    [
        "/buildmax:accept feature all passed",
        '\n\n<pasted_content id="f3c6">\n/buildmax:accept all passed\n</pasted_content id="f3c6">\n',
    ],
)
def test_the_user_hands_in_results_by_a_prompt_also_when_it_is_long(app, prompt):
    app.guide()
    assert "accepted" in accept.answer(prompt, str(app.repo.folder))


@pytest.mark.parametrize(
    "prompt",
    [
        "Please run /buildmax:accept all passed",
        "<task-notification>\n/buildmax:accept all passed</task-notification>",
        "/buildmax:accepted all passed",
        "What next?",
    ],
)
def test_other_prompts_and_reports_of_agents_accept_nothing(prompt):
    assert accept.answer(prompt, "a folder that is not looked at") is None


def test_the_hook_answers_in_plain_text(app):
    app.guide()
    call = {"prompt": "/buildmax:accept all passed", "cwd": str(app.repo.folder)}
    script = [sys.executable, "-I", "-S", accept.__file__]
    done = subprocess.run(
        script, input=json.dumps(call), capture_output=True, text=True, check=True
    )
    assert done.stdout.startswith("buildmax: ")
    assert app.shown()["outcome"] == "accepted"
    assert log.rows(*app.where)[-1]["action"] == "accept preview"


# The progress


def test_an_open_preview_ends_the_build_once_and_what_the_user_says_begins_again(app, capsys):
    assert "  80%" not in app.next()  # It asks for the guide, and goes on.
    shown = app.guide()
    assert shown.index("  100%\nBuild: feature, 0 min") < shown.index(app.shown()["url"])
    assert "min\n" not in app.next()
    build.main("check")  # Nothing begins as long as the user tries it.
    assert "progress.py" not in capsys.readouterr().out
    shown = app.paste("failed")
    assert shown.index("Build: feature, 0 min") < shown.index("progress.py")
    assert shown.index("progress.py") < shown.index("start feature")


def test_a_preview_that_is_not_open_yet_cannot_be_accepted(app):
    app.guide()
    with state.change(*app.where) as current:
        current["preview"]["url"] = ""  # As while the next one is made.
    answer = accept.answer("/buildmax:accept all passed", str(app.repo.folder))
    assert "not open yet" in answer
    assert app.shown()["outcome"] is None


def test_the_preview_and_its_results_work_without_progress(app, monkeypatch):
    monkeypatch.setattr(progress, "change", lambda *_: 1 / 0)
    assert "is open: http" in app.guide()
    assert "accepted feature" in app.paste("passed")
    assert app.shown()["outcome"] == "accepted"


def test_cancel_takes_the_acceptance_back_and_the_preview_opens_again(app, capsys):
    app.guide()
    app.paste("passed")
    decide.main("cancel", "")
    build.main("check")
    build.main("start", "feature")
    assert "is open: http" in capsys.readouterr().out
    assert app.shown()["outcome"] is None
