"""What comes after the pull request: the merge, the live app or the tag, the smoke tests, the end."""

import io
import re
import subprocess
import sys
import threading
import time
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import ENTRY, LOCK, MERGES, STAND_IN, TESTS, App, Shipped

from buildmax import (
    accept,
    build,
    changelog,
    decide,
    guard,
    hosts,
    progress,
    release,
    ship,
    show,
    smoke,
    state,
    tags,
)
from buildmax.state import StateError

GOOD = {"/": '<script src="/a.js"></script>', "/a.js": "let a"}


@pytest.fixture(autouse=True)
def quick(monkeypatch, request):
    """Take the waiting out, and the checks before the merge, which test_ship.py is about."""
    for module in (release, smoke):
        monkeypatch.setattr(module, "PAUSE", 0.01)
    monkeypatch.setattr(release, "WAIT", 0.05)
    if "all_checks" not in request.keywords:
        monkeypatch.setattr(ship, "_check", lambda _: ([], ["Checked."]))


@pytest.fixture
def web():
    """Yield the pages of a small web server, by their path, and its address."""
    pages = dict(GOOD)

    class Answer(BaseHTTPRequestHandler):
        def do_GET(self):
            text = pages.get(self.path)
            self.send_response(200 if text is not None else 500)
            kind = (
                "javascript" if self.path.endswith(".js") and text and "<" not in text else "html"
            )
            self.send_header("Content-Type", f"text/{kind}")
            self.end_headers()
            self.wfile.write((text or "broken").encode())

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("localhost", 0), Answer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    pages["address"] = f"http://localhost:{server.server_port}"
    yield pages
    server.shutdown()


def is_closed(shipped):
    return not state.load(shipped.repo.common_dir)


# The merge


@pytest.mark.all_checks
def test_without_a_remote_or_a_host_the_feature_is_merged_and_closed(shipped):
    shipped.next()
    shown = shipped.entry()
    assert "merged into main" in shown
    assert "not connected to Vercel or Cloudflare" in shown
    assert "from the approved spec" in shown
    assert is_closed(shipped)
    assert shipped.git("branch", "--format=%(refname:short)") == "main"  # Git says it is merged.
    assert "### [1]" in shipped.changelog()
    assert guard.refusal(str(shipped.repo.folder / "shop.py"), by_helper=False) is None
    assert shipped.outcomes("ship") == ["passed"]


def on_feat(shipped):
    """Put the feature on the branch that it gets now. The others here are as 0.3.0 opened them."""
    shipped.git("branch", "-m", "feat/feature")
    with state.change(*shipped.where) as current:
        current["branch"] = current["tickets"]["T1"]["branch"] = "feat/feature"


@pytest.mark.all_checks
def test_without_a_remote_a_feat_branch_is_merged_and_goes(shipped):
    on_feat(shipped)
    shipped.next()
    assert "merged into main" in shipped.entry()
    assert shipped.git("branch", "--format=%(refname:short)") == "main"
    assert "### [1]" in shipped.git("show", "main:CHANGELOG.md")


def test_the_pull_request_comes_from_the_feat_branch_which_goes_after_the_merge(remote):
    on_feat(remote)
    remote.gh(create='echo "$@" > "$0.create"; echo https://github.com/me/shop/pull/1')
    assert "is shipped" in remote.entry()
    assert "--head feat/feature " in (remote.programs.bin / "gh.create").read_text()
    assert remote.git("branch", "--format=%(refname:short)") == "main"
    assert remote.git("rev-parse", "origin/main^2") == remote.git(
        "rev-parse", "origin/feat/feature"
    )


def test_work_in_a_folder_with_the_main_branch_is_never_lost(shipped):
    shipped.on_main()
    (shipped.main / "test_a.py").write_text("mine")
    with pytest.raises(StateError, match="main could not be moved"):
        shipped.entry()
    assert (shipped.main / "test_a.py").read_text() == "mine"
    (shipped.main / "test_a.py").unlink()
    (shipped.main / "mine.txt").write_text("mine")
    assert "is shipped" in shipped.next()
    assert (shipped.main / "mine.txt").read_text() == "mine"


def test_the_pull_request_is_merged_through_github_with_exactly_what_was_checked(remote):
    remote.gh(merge=f'echo "$@" > "$0.merge"\n{MERGES}')
    shown = remote.entry()
    head = remote.git("rev-parse", "origin/main^2")
    call = (remote.programs.bin / "gh.merge").read_text()
    assert (
        call == f"pr merge https://github.com/me/shop/pull/1 --merge --match-head-commit {head}\n"
    )
    assert "is shipped" in shown
    assert is_closed(remote)
    assert remote.git("rev-parse", "main") == remote.git("rev-parse", "origin/main")


@pytest.mark.parametrize(
    ("bucket", "says"),
    [("pending", "still runs: tests"), ("fail", "GitHub's check `tests` failed")],
)
def test_nothing_merges_while_a_check_at_github_runs_or_after_it_failed(remote, bucket, says):
    checks = remote.programs.bin / "gh.checks"
    checks.write_text(f'[{{"name": "tests", "bucket": "{bucket}", "link": "https://x"}}]')
    try:
        shown = remote.entry()
    except StateError as reason:
        shown = str(reason)
    assert says in shown
    assert not any(call.startswith("pr merge") for call in remote.programs.calls("gh"))
    checks.write_text('[{"name": "tests", "bucket": "pass"}]')
    assert "is shipped" in remote.next()


def test_what_the_rules_of_github_refuse_is_not_bypassed(remote):
    remote.gh(merge="echo 'the base branch policy prohibits the merge' >&2; exit 1")
    with pytest.raises(StateError, match="policy prohibits the merge"):
        remote.entry()
    remote.gh(merge=":")  # As a merge queue does.
    with pytest.raises(StateError, match="has not merged it yet"):
        remote.next()
    assert not is_closed(remote)
    assert not any("--admin" in call or "--auto" in call for call in remote.programs.calls("gh"))


def test_a_main_branch_that_moves_during_the_checks_is_checked_first(remote, monkeypatch):
    moves = "git -C ../main push -q origin main; echo '[]'"
    remote.on_main(late__py="")
    remote.gh(checks=moves)
    checked = []
    monkeypatch.setattr(ship, "_check", lambda here: (checked.append(here.main), ([], []))[1])
    assert "is shipped" in remote.entry()
    assert len({*checked}) == len(checked) == 2
    assert remote.git("show", "origin/main^2:late.py") == ""


# The live app


class Online:
    """Stands in for the tool of Vercel, as the real one (58.5.1) behaved with a real account."""

    def __init__(self, shipped, address):
        self.shipped, self.bin = shipped, shipped.programs.bin
        folder = shipped.repo.folder / ".vercel"
        folder.mkdir()
        (folder / "project.json").write_text('{"projectId": "prj_1", "orgId": "team_1"}')
        shipped.git("config", "buildmax.live", address)
        self.set(live="old", latest="old", git="null")
        deploy = (
            'ls -a > "$0.sent"; echo new > "$0.latest"; [ -e "$0.held" ] || echo new > "$0.live"; '
            """echo '{"id": "new", "url": "https://shop-1.vercel.app", "target": "production"}'"""
        )
        shipped.programs.program(
            "vercel",
            f"""case "$1" in
api) case "$2" in
  */domains*) echo '{{"domains": [{{"name": "www.shop.app", "redirect": "shop.vercel.app"}},
    {{"name": "shop.vercel.app", "redirect": null, "gitBranch": null}}]}}' ;;
  # What was uploaded after a rollback stays without names here, also once it is live.
  *) [ -e "$0.held" ] && [ "$(cat "$0.live")" = new ] || names='"shop.vercel.app"'
    echo '{{"link": '$(cat "$0.git")', "targets": {{"production": {{"alias": ['$names']}}}}}}' ;;
  esac ;;
list) echo '{{"deployments": [{{"id": "'$(cat "$0.latest")'"}}]}}' ;;
inspect) echo '{{"id": "'$(cat "$0.live")'"}}' ;;
deploy) {deploy} ;;
promote) echo "$2" > "$0.live" ;;
rollback) [ ! -e "$0.far" ] || {{ echo "Error: To rollback further than the previous production \
deployment, upgrade to pro. (402)" >&2; exit 1; }}
  echo "$2" > "$0.live"; touch "$0.held" ;;
esac""",
        )

    def set(self, **values):
        for name, value in values.items():
            (self.bin / f"vercel.{name}").write_text(value)

    def said(self, *words):
        return [call for call in self.shipped.programs.calls("vercel") if call.split()[0] in words]


@pytest.fixture
def online(shipped, web):
    return Online(shipped, web["address"])


def test_an_app_on_vercel_goes_live_once_without_the_guide(online, web):
    (online.shipped.repo.folder / ".env.local").write_text("KEY=1")
    shown = online.shipped.entry()
    assert online.said("deploy") == ["deploy --prod --yes --json"]
    assert online.said("promote") == []
    sent = (online.bin / "vercel.sent").read_text().split()
    assert {".vercel", "test_a.py"} < {*sent}
    assert not any("guide" in name or ".env" in name for name in sent)
    assert f"live at Vercel: {web['address']}" in shown
    assert is_closed(online.shipped)


def test_a_project_that_vercel_deploys_from_git_is_not_deployed_twice(online):
    online.set(git='{"type": "github", "productionBranch": "main"}')
    assert "no new version came" in online.shipped.entry()
    assert online.said("deploy") == []
    online.set(latest="new", live="new")
    assert "is shipped" in online.shipped.next()


def test_what_git_deployed_before_the_merge_is_expected_to_do_so_again(online):
    with state.change(*online.shipped.where) as current:
        current.update(step="ship", main="main")
        current["release"] = {
            "lines": [],
            "before": {"live": "old", "latest": "old", "by_git": True},
        }
        current["release"]["commit"] = online.shipped.git("rev-parse", "main")
    assert "no new version came" in online.shipped.next()
    assert online.said("deploy") == []


def test_the_command_of_the_user_only_names_the_long_step(online, capsys):
    build.main("check")
    assert re.search(
        "Ship: feature, 0 min(.|\n)*progress.py(.|\n)*start feature` .*`run_in_background`",
        capsys.readouterr().out,
    )
    assert online.said("deploy", "list") == []


def test_after_a_rollback_the_new_version_is_promoted(online):
    (online.bin / "vercel.held").touch()
    assert "is shipped" in online.shipped.entry()
    assert online.said("promote") == ["promote new --yes --timeout 4m"]


def test_a_version_that_the_free_plan_does_not_roll_back_to_is_promoted(broken):
    (broken.bin / "vercel.far").touch()
    decide.main("restore", "")
    assert broken.said("rollback", "promote")[1:] == ["promote old --yes --timeout 4m"]
    assert broken.shipped.outcomes("restore") == ["passed"]


def test_a_host_that_cannot_be_asked_stops_before_the_merge(online):
    online.shipped.programs.program("vercel", "echo 'run vercel login'; exit 1")
    with pytest.raises(StateError, match="`vercel login`"):
        online.shipped.entry()
    assert online.shipped.git("log", "-1", "--format=%s", "main") == "first"


@pytest.fixture
def broken(online, web):
    page = web.pop("/")
    online.shipped.shown = online.shipped.entry()
    web["fixed"] = page
    return online


def test_a_broken_live_app_is_told_at_once_with_the_way_back(broken, web):
    shipped = broken.shipped
    assert "answers with the error 500" in shipped.shown
    assert "`/buildmax:restore` brings the version before back" in shipped.shown
    assert "not the database or the settings" in shipped.shown
    assert broken.said("rollback") == []
    decide.main("restore", "")
    assert broken.said("rollback") == ["rollback old --yes --timeout 4m"]
    assert guard.refusal(str(shipped.repo.folder / "shop.py"), by_helper=False) is None

    assert "brief R1 feature" in shipped.next()
    assert shipped.app.saved()["step"] == "build"
    shipped.app.build.write({"shop.py": "FIXED = 1\n"}, "R1")
    shipped.app.build.finish("R1", message="🐛 fix: the page\n\n- shop.py")
    web["/"] = web["fixed"]
    with state.change(*shipped.where) as current:
        current["review"]["commit"] = shipped.git("rev-parse", "HEAD")
    assert "is shipped" in shipped.accept().entry()
    assert broken.said("promote") == ["promote new --yes --timeout 4m"]


def test_a_smoke_test_runs_each_time_and_nothing_is_deployed_again(broken, web):
    assert "error 500" in broken.shipped.next()
    web["/"] = web["fixed"]
    assert "is shipped" in broken.shipped.next()
    assert len(broken.said("deploy")) == 1
    assert broken.shipped.outcomes("smoke tests") == ["failed", "failed", "passed"]
    assert broken.shipped.outcomes("merge") == ["passed"]


def test_the_user_can_let_a_failed_smoke_test_pass(broken):
    decide.main("cancel", "LIV-1.1 the start page is empty on purpose")
    assert "the start page is empty on purpose" in broken.shipped.next()
    assert is_closed(broken.shipped)


def test_a_repair_that_the_user_drops_after_the_way_back_is_not_called_live(broken):
    decide.main("restore", "")
    assert "brief R1 feature" in broken.shipped.next()
    decide.main("cancel", "LIV-1.1 I repair it by hand")
    shown = broken.shipped.next()
    assert is_closed(broken.shipped)
    assert "The version before is live again, and this feature is not." in shown


def test_an_interruption_after_the_deployment_does_not_deploy_again(online, monkeypatch):
    real = release.smoke.app
    monkeypatch.setattr(release.smoke, "app", lambda *_: (_ for _ in ()).throw(KeyboardInterrupt))
    with suppress(KeyboardInterrupt):
        online.shipped.entry()
    monkeypatch.setattr(release.smoke, "app", real)
    assert "is shipped" in online.shipped.next()
    assert len(online.said("deploy")) == 1


@pytest.fixture
def cloudflare(shipped, web):
    """An accepted app at Cloudflare. The stand-in answers as wrangler 4.177 did on a real account."""
    (shipped.repo.folder / "wrangler.jsonc").write_text('{"name": "shop"}')
    shipped.git("add", ".")
    shipped.git("commit", "-q", "--amend", "--no-edit")
    shipped.accept()
    with state.change(*shipped.where) as current:
        current["review"]["commit"] = shipped.git("rev-parse", "HEAD")
    shipped.programs.program(
        "wrangler",
        """case "$1" in
deployments) [ -e "$0.live" ] || { cat "$0.none" >&2; exit 1; }
  echo '{"id": "d", "source": "wrangler", "strategy": "percentage", "versions": ['
  echo '{"version_id": "'$(cat "$0.live")'", "percentage": 100}], "created_on": "2027"}' ;;
deploy) cat dist/index.html > "$0.sent"; echo v2 > "$0.live"
  { echo '{"type": "wrangler-session", "version": 1, "wrangler_version": "4.177.0"}'
  echo '{"type": "deploy", "version": 1, "version_id": "v2", "targets": '$(cat "$0.at")'}'
  } > "$WRANGLER_OUTPUT_FILE_PATH" ;;
rollback) echo "$2" > "$0.live" ;;
esac""",
    )
    (shipped.programs.bin / "wrangler.at").write_text(f'["{web["address"]}"]')
    return shipped


def test_an_app_on_cloudflare_is_built_and_deployed_and_can_go_back(cloudflare, web):
    (cloudflare.programs.bin / "wrangler.live").write_text("v1")
    del web["/a.js"]
    shown = cloudflare.entry()
    assert "/a.js answers with the error 500" in shown
    assert "guide" not in (cloudflare.programs.bin / "wrangler.sent").read_text()
    decide.main("restore", "")
    assert (cloudflare.programs.bin / "wrangler.live").read_text() == "v1\n"


@pytest.mark.parametrize(
    "says",
    [
        "A request to the Cloudflare API (/accounts/1/workers/scripts/shop/deployments) failed.\n"
        + "  This Worker does not exist on your account. [code: 10007]\n",
        "The Worker shop has no deployments.\n",  # After a preview, which makes an empty Worker.
    ],
)
def test_the_first_version_of_a_worker_goes_live(cloudflare, says):
    (cloudflare.programs.bin / "wrangler.none").write_text(says)
    assert "is shipped" in cloudflare.entry()


@pytest.mark.parametrize(
    ("targets", "address"),
    [
        ('["schedule: 0 * * * *", "shop.com/* (zone name: shop.com)"]', "https://shop.com/"),
        ('["shop.com (custom domain)"]', "https://shop.com"),
        ("[]", ""),
    ],
)
def test_the_address_at_cloudflare_is_read_from_all_that_it_lists(cloudflare, targets, address):
    (cloudflare.programs.bin / "wrangler.at").write_text(targets)
    copy = show.Copy(str(cloudflare.repo.folder), "HEAD", LOCK)
    assert hosts.Cloudflare().deploy(copy, "") == address


def test_workers_builds_and_own_workflows_deploy_by_themselves(remote):
    here = str(remote.repo.folder)
    assert not hosts.by_workflow(here)
    (remote.repo.folder / ".github/workflows").mkdir(parents=True)
    (remote.repo.folder / ".github/workflows/a.yml").write_text("run: npx wrangler deploy\n")
    assert hosts.by_workflow(here)
    remote.programs.program("gh", "echo cloudflare-workers-and-pages")
    assert hosts.Cloudflare().by_git(here, "main")


# The smoke tests


@pytest.mark.parametrize(
    ("pages", "says"),
    [
        ({}, ""),
        ({"/": None}, "error 500"),
        ({"/a.js": "<html>"}, "/a.js is missing"),
        ({"/": '<script src="/buildmax-guide.js"></script>'}, "testing guide"),
    ],
)
def test_what_is_wrong_with_the_live_app_is_said(web, tmp_path, pages, says):
    web.update(pages)
    try:
        shown = smoke.app(web["address"], str(tmp_path))
    except StateError as reason:
        shown = str(reason)
    assert (says or "loads its files") in shown


@pytest.mark.parametrize(
    ("said", "expected"),
    [("SHOWN", "also in a real browser"), ("EMPTY no key", "stays empty in a browser. no key")],
)
def test_an_app_that_stays_blank_in_a_browser_is_broken(online, said, expected):
    online.shipped.programs.program("node", f"echo '{said}'")
    assert expected in online.shipped.entry()


# Tools


@pytest.fixture
def tool(opened, monkeypatch, tmp_path):
    """A Python tool that the user accepted, with a remote that is not at GitHub."""
    monkeypatch.setattr(show.tempfile, "tempdir", str(tmp_path))
    app = App(opened(tickets=None), [])
    programs = app.build.programs
    programs.program("gitleaks", "echo '[]'")
    app.repo.git("branch", "main", "HEAD^")
    app.repo.git("init", "-q", "--bare", "-b", "main", str(tmp_path / "remote"))
    app.repo.git("remote", "add", "origin", str(tmp_path / "remote"))
    app.repo.git("push", "-q", "origin", "main")
    app.commit(
        pyproject__toml='[project]\nname = "shop"\nversion = "0.1.0"\n[project.scripts]\nshop = "x"\n',
        uv__lock='[[package]]\nname = "shop"\nversion = "0.1.0"\n',
        test_a__py=TESTS["test_a.py"],
    )
    programs.program("osv-scanner", "exit 128")
    programs.program(
        "uv",
        f'mkdir -p "$UV_TOOL_BIN_DIR"; ln -sf "{STAND_IN}" "$UV_TOOL_BIN_DIR/shop"; '
        'echo "echo $SAYS; exit $ENDS" > "$UV_TOOL_BIN_DIR/shop.script"',
    )
    monkeypatch.setenv("ENDS", "0")
    app.reviewed()
    return Shipped(app, tmp_path / "main").accept()


def test_a_tool_ships_as_a_tagged_release_that_is_installed_and_run(tool):
    assert "v0.1.0" in tool.entry()
    assert is_closed(tool)
    remote = tool.git("ls-remote", "origin")
    assert tool.git("rev-parse", "v0.1.0^{}") == tool.git("rev-parse", "origin/main")
    assert "refs/tags/v0.1.0" in remote


def test_the_next_number_is_in_the_files_without_a_new_acceptance(tool):
    tool.git("tag", "v0.1.0", "main")
    assert "changelog entry" in tool.next()
    assert 'version = "0.2.0"' in tool.git("show", "HEAD:pyproject.toml")
    assert 'version = "0.2.0"' in tool.git("show", "HEAD:uv.lock")
    assert "v0.2.0" in tool.entry()
    assert tool.git("tag", "--list").split() == ["v0.1.0", "v0.2.0"]


def test_a_tool_that_does_not_start_keeps_its_tag_and_names_the_release_before(tool, monkeypatch):
    tool.git("tag", "v0.0.9", "main")
    monkeypatch.setenv("SAYS", "Traceback")
    monkeypatch.setenv("ENDS", "1")
    shown = tool.entry()
    assert "`shop --help` does not work" in shown
    assert "v0.0.9 is still there" in shown
    assert "v0.1.0" in tool.git("tag", "--list")
    assert "brief R1" not in tool.next()
    assert tool.outcomes("tag release") == ["passed"]


@pytest.mark.parametrize(
    ("known", "file", "expected"),
    [
        ([], None, "v0.1.0"),
        ([], "0.3.1", "v0.3.1"),
        ([], "0.0.0", "v0.1.0"),
        (["v0.9.0", "v0.10.2", "nightly"], "0.10.2", "v0.11.0"),
        (["1.2.0"], "2.0.0", "2.0.0"),
        (["1.2.0"], None, "1.3.0"),
    ],
)
def test_the_next_number(known, file, expected):
    assert tags.next_tag(known, file) == expected


def test_a_tag_is_never_moved(repo):
    repo.git("tag", "v1.0.0")
    repo.commit("more")
    with pytest.raises(StateError, match="never moves a tag"):
        tags.make(str(repo.folder), "v1.0.0", repo.git("rev-parse", "HEAD"), "x")


# The progress


@pytest.fixture
def seen(monkeypatch):
    """What the timer would show after each change: the percentage and what happens now."""
    found, real = [], progress.work

    def work(common_dir, feature, *args):
        shown = real(common_dir, feature, *args)
        with state.change(common_dir, feature) as current:
            bar, title, *_, now, _ = progress._block(feature, current).split("\n")
        assert title == f"Ship: {feature}, 0 min"
        found.append((int(bar.split()[1][:-1]), now.partition("Now: ")[2]))
        return shown

    monkeypatch.setattr(progress, "work", work)
    return found


def shown_to_the_user(shipped):
    """Ship as the user and the main thread do, and return all that is printed on the way."""
    answer = accept.answer("/buildmax:accept all passed", str(shipped.repo.folder))
    return [answer, shipped.next(), shipped.entry()]


def await_acceptance(shipped):
    with state.change(*shipped.where) as current:
        current["preview"].update(outcome=None, url="x")


def test_an_app_shows_each_step_from_the_acceptance_until_it_is_live(online, remote, seen):
    await_acceptance(remote)
    first, asks, last = shown_to_the_user(remote)
    assert first.index("  0%\nShip: feature, 0 min") < first.index("progress.py")
    assert last.startswith("Show the user this block first")
    assert "  100%\nShip: feature, 0 min\nDone: it is merged.\n\nfeature is shipped" in last
    assert f"{first}{asks}{last}".count("Ship: feature") == 2
    assert seen[1:] == [
        (0, "buildmax takes in the newest main branch."),
        (0, "the last checks run."),
        (20, "Claude writes the changelog entry."),
        (20, "buildmax takes in the newest main branch."),
        (40, "the last checks run again, now with the changelog entry."),
        (40, "the pull request opens."),
        (40, "buildmax waits for the checks at GitHub."),
        (40, "the merge runs."),
        (60, "the new version goes online."),
        (80, "the smoke tests try the live app."),
    ]


def test_a_tool_shows_its_release_and_the_try_of_it(tool, seen):
    await_acceptance(tool)
    *_, last = shown_to_the_user(tool)
    assert "  100%\nShip: feature, 0 min" in last
    assert seen[-2:] == [
        (60, "the release gets its tag."),
        (80, "the release is installed and started."),
    ]


def test_a_problem_after_the_merge_stops_the_clock_and_a_repair_goes_on(broken):
    shipped = broken.shipped
    assert "Now: buildmax waits for your decision about LIV-1.1." in shipped.shown
    assert "since" not in shipped.app.saved()["progress"]
    decide.main("retry", "LIV-1.1 the page is empty")
    assert "brief R1 feature" in shipped.next()
    kept = shipped.app.saved()["progress"]
    assert (kept["stage"], kept["best"], "since" in kept) == ("ship", 80, True)


def test_shipping_goes_on_without_its_progress(online, monkeypatch):
    monkeypatch.setattr(progress, "change", lambda *_: 1 / 0)
    assert online.shipped.next().startswith("The last checks passed.")
    assert online.shipped.entry().startswith("feature is shipped")


# What the user types while it ships


def test_cancel_stops_shipping_until_the_merge_itself(remote, monkeypatch, capsys):
    main = remote.git("rev-parse", "origin/main")
    remote.next()
    changelog.take(*remote.where, ENTRY)
    started = []

    def wait(*_):
        command = [sys.executable, decide.__file__, "cancel", ""]
        started.append(subprocess.Popen(command, stdout=subprocess.PIPE, text=True))
        time.sleep(20)  # The cancel ends this.

    with monkeypatch.context() as patch:
        patch.setattr(release, "_wait_for_github", wait)
        with pytest.raises(SystemExit):
            build.main("start", "feature")
    assert "Cancelled the build" in started[0].communicate()[0]
    assert remote.app.saved()["step"] == "spec"
    assert remote.app.shown()["outcome"] is None  # To ship it, the user accepts again.
    assert remote.git("ls-remote", "origin", "main").split()[0] == main

    with state.change(*remote.where) as current:
        current.update(step="build")
    remote.accept()
    real = ship.github

    def github(folder, *args):
        if args[0] == "merge":
            decide.main("cancel", "")
        return real(folder, *args)

    monkeypatch.setattr(ship, "github", github)
    build.main("start", "feature")
    shown = capsys.readouterr().out
    assert "Nothing was cancelled, because feature is being merged at this moment" in shown
    assert "feature is shipped" in shown


def test_restore_and_wrong_do_not_wait_for_a_call_that_ships(broken, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("The page is empty."))
    with build.alone(*broken.shipped.where):
        decide.main("restore", "")
        with pytest.raises(StateError, match="Nothing was recorded, because buildmax ships"):
            build.main("wrong", "feature")
    assert "still being put online" in capsys.readouterr().out
    assert broken.said("rollback") == []
    decide.main("restore", "")
    assert len(broken.said("rollback")) == 1
