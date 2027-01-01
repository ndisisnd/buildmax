"""Reviews a small Python feature that is built, with the real git."""

import re

import pytest
from conftest import ALL, SMALL, planned

from buildmax import build, decide, helper, log, preview, review, state
from buildmax.state import StateError

OLD = "def old_total(items):\n    return sum(items)\n\n\ndef show():\n    return old_total([1])\n"
CODE = """\
def total(items):
    return sum(set(items))


def spare(items):
    return items


def show():
    return total([1])
"""
FAILS = "from shop import total\n\ndef test_same_twice():\n    assert total([2, 2]) == 4\n"
BUG = f"""## bug | Critical | shop.py:1-2
Two equal amounts count once.
test: test_twice.py
{FAILS}"""
UNUSED = "## unused | Major | shop.py:5-6\nNothing calls it.\nname: spare\n"


class Feature:
    """A feature with everything built, and the round of its review."""

    def __init__(self, build):
        self.build, self.repo, self.where = build, build.repo, build.where

    def next(self):
        return build.next_steps(*self.where)

    def saved(self):
        return state.load(self.repo.common_dir)["feature"]

    def commit(self, **files):
        for name, text in files.items():
            (self.repo.folder / f"{name}.py").write_text(text)
        self.repo.git("add", ".")
        self.repo.git("commit", "-q", "-m", "a story about the work")

    def built(self, *names):
        with state.change(*self.where) as current:
            build.finish_ticket(current, "T1", names or None)

    def report(self, text):
        commit = re.search(r"report feature (\w+)", review.brief(*self.where))[1]
        return review.report(*self.where, commit, text)

    def repair(self, id="R1", **files):
        """Repair as a helper does: a failing test for each finding that needs one, then the code."""
        work = self.build.work(id)
        if work.unproven():
            tests = [
                f"def test_{re.sub(r'[^a-z0-9]', '_', name.lower())}(): "
                f"import shop; assert shop.show() == {files['show']}\n"
                for name in work.unproven()
            ]
            self.build.write({"test_repair.py": "".join(tests)}, id)
            self.build.red(id)
        text = f"def show():\n    return {files['show']}\n"
        self.build.write({"shop.py": text}, id)
        return self.build.finish(id, message="🐛 fix: it\n\n- shop.py, test_repair.py")


@pytest.fixture
def feature(opened, repo, monkeypatch):
    # What comes after the review is in test_preview.py.
    monkeypatch.setattr(preview, "after_review", lambda *given: "\n".join(given[2]))
    (repo.folder / "shop.py").write_text(OLD)
    (repo.folder / "other.py").write_text("import json\n\nVALUE = 1\n")
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", "before")
    repo.git("branch", "main")
    found = Feature(opened(tickets=None))
    found.commit(shop=CODE)
    found.built()
    return found


# When a review starts, and what the reviewer gets


def test_the_review_starts_by_itself_when_everything_is_built(opened):
    feature = Feature(opened(tickets=None))
    feature.built("CSV-1.1")
    assert "buildmax:reviewer" not in feature.next()
    feature.built("CSV-1.2", "CSV-1.3")
    assert re.search(r'buildmax:reviewer` .*\n.*review.py" brief feature', feature.next())


def test_the_reviewer_gets_the_spec_and_only_the_change_of_the_feature(feature):
    feature.repo.git("switch", "-q", "main")
    feature.commit(from_main="MAIN = 1\n")
    feature.repo.git("switch", "-q", "feature")
    feature.repo.git("merge", "-q", "main")
    (feature.repo.folder / "uv.lock").write_text("locked")
    (feature.repo.folder / ".hidden").write_text("locked")
    feature.commit(more="MORE = 1\n")

    shown = review.brief(*feature.where)
    assert "CSV-1.1 | Major | WHEN the user downloads" in shown
    assert "- Other file types." in shown
    assert "    2 +    return sum(set(items))\n" in shown
    assert "      -def old_total(items):\n" in shown
    for other in ("MAIN", "locked", "story"):
        assert other not in shown


def test_a_very_large_change_is_named_and_not_printed(feature):
    feature.commit(big="x = 1\n" * 9000)
    shown = review.brief(*feature.where)
    assert len(shown) < 30000
    assert re.search(r"big\.py.* Read .*1-9000", shown)
    assert "+def spare" in shown


# The proof rule


@pytest.mark.parametrize(
    ("finding", "reason"),
    [
        (BUG.replace("Critical", "Minor"), "Critical or Major"),
        (UNUSED.replace("unused", "style"), "kind"),
        (UNUSED.replace(":5-6", ""), "file:first-last"),
        (UNUSED.replace("5-6", "5-600"), "no lines"),
        (BUG.replace("shop.py:1-2", "other.py:1-3"), "before this feature"),
        (BUG.replace("Two equal amounts count once.\n", ""), "sentence"),
        ("## bug | Major | shop.py:1-2\nIt is wrong.\n", "`test:` or `steps:`"),
        (BUG.replace("== 4", "== 2"), "passes"),
        (BUG.replace("import total", "import totals"), "did not load"),
        (BUG.replace("test_twice.py", "shop.py"), "new test file"),
        (BUG.replace("test_twice.py", "../test_twice.py"), "new test file"),
        (UNUSED.replace("5-6", "1-2").replace("spare", "total"), r"shop\.py:10"),
        (UNUSED.replace("spare", "nobody"), "`name:`"),
        ("## extra | Major | other.py:1-3\nNo criterion needs it.\n", "before this feature"),
        ("## limit | Major | shop.py:1-2\nIt is long.\n", "kind"),
    ],
)
def test_a_finding_without_proof_is_refused_and_not_sent_to_the_build(feature, finding, reason):
    assert re.search(f"Refused.*{reason}", feature.report(finding))
    assert feature.saved()["review"]["findings"] == {}
    assert feature.repo.git("status", "--porcelain", "--ignored") == ""
    assert "R1" not in feature.next()
    [row] = feature.build.rows("refuse finding")
    assert row["outcome"] == "failed"


def test_proven_findings_go_to_one_helper_with_the_failing_test(feature):
    steps = "## bug | Major | shop.py:9-10\nIt shows one.\nsteps: Open the page.\nLook at it.\n"
    shown = feature.report(f"{BUG}\n{UNUSED}\n{steps}\n## extra | Major | shop.py:5-6\nToo much.\n")
    assert "Recorded" in shown
    assert "REV-1.4" in shown
    assert feature.repo.git("status", "--porcelain", "--ignored") == ""

    shown = feature.next()
    assert shown.count("buildmax:helper") == 1
    assert "brief R1 feature" in shown
    shown = helper.brief(feature.build.work("R1"))
    for text in (
        "REV-1.1 | Critical | shop.py:1-2: Two equal amounts count once.",
        "assert total([2, 2]) == 4",
        "Open the page. Look at it.",
        "test level: REV-1.1, REV-1.3.",
        "only what these findings name",
    ):
        assert text in shown


def test_old_code_that_the_feature_left_unused_is_a_finding(opened, repo):
    (repo.folder / "shop.py").write_text(OLD)
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", "before")
    feature = Feature(opened(tickets=None))
    feature.commit(shop=OLD.replace("old_total([1])", "1"))
    feature.built()
    left = "## unused | Major | shop.py:1-2\nNothing calls it now.\nname: old_total\n"
    assert "REV-1.1" in feature.report(left)


def test_a_whole_file_that_nothing_uses_is_reported_by_its_path(opened, repo):
    (repo.folder / "page.py").write_text("import tool\nICON = 'old.png'\nLOGO = 'new.png'\n")
    for name in ("old.png", "new.png", "tool.py", "apart.txt"):
        (repo.folder / name).write_bytes(b"\0\xff")
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", "before")
    feature = Feature(opened(tickets=None))
    feature.commit(page="LOGO = 'new.png'\n", CHANGELOG="")
    feature.built()
    head = "## unused | Major | {}\nNothing uses it.\n"
    shown = feature.report(
        "".join(map(head.format, ("old.png", "tool.py", "new.png", "apart.txt", "no.png")))
    )
    assert "Recorded: REV-1.1, REV-1.2." in shown
    for reason in (
        r"new\.png: It is used in page\.py:1",
        r"apart\.txt: This was there before",
        r"no\.png: There is no file",
    ):
        assert re.search(reason, shown)


# What scripts find


def test_a_script_finds_a_file_that_became_too_long(feature):
    feature.commit(size="x = 1\n" * 501, test_size="x = 1\n" * 501, fits="x = 1\n" * 500)
    feature.report("none")
    found = [finding["text"] for finding in feature.saved()["review"]["findings"].values()]
    assert found == ["Major | size.py:1-501: This file has 501 lines. The limit is 500. | none"]


def test_an_unreliable_test_of_this_feature_is_a_finding_until_its_file_changes(feature):
    feature.commit(test_new="def test_a(): pass\ndef test_b(): pass\n")
    hash = feature.repo.git("rev-parse", "HEAD:test_new.py")
    unstable = [
        ["dependent", "test_new > test_a", "test_new.py", hash],
        ["flaky", "test_new > test_b", "test_new.py", "an older one"],
    ]
    for _ in range(2):  # As in two runs of the tests.
        log.add(*feature.where, "tests", "dependent", unstable=unstable)
    feature.report("none")
    [finding] = feature.saved()["review"]["findings"].values()
    assert finding["text"].startswith("Major | test_new.py:1-1: The log calls this test dependent")


# Two rounds


def test_the_second_round_looks_only_at_the_repairs_and_is_the_last(feature):
    feature.report(f"{BUG}\n{UNUSED}")
    feature.next()
    assert "REV-1.1, REV-1.2 are on the branch" in feature.repair(show=3)

    assert "buildmax:reviewer" in feature.next()
    shown = review.brief(*feature.where)
    assert "Two equal amounts" in shown
    assert "+    return 3" in shown
    assert "CSV-1.1 | Major" in shown
    feature.commit(later="LATER = 1\n")
    feature.report("none")

    feature.commit(after="AFTER = 1\n")
    shown = feature.next()
    assert "buildmax:reviewer" not in shown
    assert "REV-1.1, repaired: Critical | shop.py:1-2: Two equal amounts count once.\n" in shown
    assert "not reviewed again" in shown
    with pytest.raises(StateError, match="two rounds"):
        review.brief(*feature.where)


def test_what_is_open_after_two_rounds_waits_for_the_user(feature, capsys):
    feature.report("none")
    feature.commit(two="def lost():\n    pass\n\n\ndef gone():\n    pass\n")
    lost = "## unused | Major | two.py:1-2\nNothing calls it.\nname: lost\n"
    feature.report(lost + lost.replace("1-2", "5-6").replace("lost", "gone"))
    shown = feature.next()
    assert "buildmax:helper" not in shown
    assert "/buildmax:retry REV-2.1" in shown
    assert "/buildmax:cancel REV-2.2 <reason>" in shown

    decide.main("cancel", "REV-2.2")
    assert "reason" in capsys.readouterr().out
    decide.main("cancel", "rev-2.2 we need it next week")
    decide.main("retry", "REV-2.1 delete it")
    assert "REV-2.1 can go on. The user's hint: delete it" in capsys.readouterr().out
    assert "brief R1 feature" in feature.next()
    assert set(feature.build.work("R1").criteria) == {"REV-2.1"}
    feature.repair(show=1)
    shown = feature.next()
    assert "REV-2.2, accepted because we need it next week: Major" in shown
    assert "buildmax:reviewer" not in shown
    assert feature.build.rows("accept finding")[0]["detail"] == "we need it next week"


def test_accepting_all_that_a_repair_was_for_ends_the_repair(feature):
    feature.report(UNUSED)
    feature.next()
    decide.main("cancel", "REV-1.1 it stays")
    assert "REV-1.1, accepted" in feature.next()


@pytest.mark.parametrize("text", ["", "It all looks fine to me."])
def test_a_report_that_says_nothing_is_no_round(feature, text):
    with pytest.raises(StateError, match="none"):
        feature.report(text)
    assert "buildmax:reviewer" in feature.next()
    feature.report("none")
    shown = feature.next()
    assert "The review found nothing." in shown
    assert "- CSV-1.1 | Major | WHEN the user downloads" in shown
    [row] = feature.build.rows("review")
    assert (row["outcome"], row["round"], row["seconds"] >= 0) == ("passed", 1, True)


def test_a_review_holds_until_the_code_changes(feature):
    feature.report("none")
    (feature.repo.folder / "README.md").write_text("words")
    feature.commit()
    assert "buildmax:reviewer" not in feature.next()
    feature.commit(new="NEW = 1\n")
    assert "buildmax:reviewer" in feature.next()


def test_a_cancelled_build_takes_no_report_and_goes_on_with_the_same_round(feature):
    feature.report(UNUSED)
    commit = feature.saved()["review"]["commit"]
    feature.next()
    decide.main("cancel", "")
    with pytest.raises(StateError, match="not being built"):
        review.report(*feature.where, commit, BUG)

    build.start_build(*feature.where, None)
    assert "brief R1 feature" in feature.next()
    assert feature.saved()["review"]["rounds"] == 1


def test_a_repair_must_make_the_unreliable_test_reliable(feature, monkeypatch):
    feature.commit(test_new="def test_a(): pass\n")
    hash = feature.repo.git("rev-parse", "HEAD:test_new.py")
    row = {"unstable": [["dependent", "test_new > test_a", "test_new.py", hash]]}
    log.add(*feature.where, "tests", "dependent", **row)
    feature.report("none")
    feature.next()

    def still(*_):
        log.add(*feature.where, "tests", "dependent", **row)
        return True, "It depends on another."

    monkeypatch.setattr(helper.run_tests, "run_tests", still)
    with pytest.raises(helper.FailedTryError, match="depends on another"):
        feature.build.finish("R1", message="x")


@pytest.mark.parametrize("branch", [None, "feat/feature"])  # None: as 0.3.0 opened it.
def test_with_tickets_a_repair_has_a_branch_of_its_own(opened, branch):
    feature = Feature(opened(SMALL, [planned(*ALL)], branch=branch))
    feature.commit(shop=CODE)
    feature.built()
    feature.report(UNUSED)
    assert "brief R1 feature" in feature.next()
    assert feature.build.ticket("R1")["branch"] == f"{branch or 'feature'}-R1"
    feature.repair(show=1)
    assert "def spare" not in (feature.repo.folder / "shop.py").read_text()


def test_a_criterion_in_no_ticket_is_not_passed_over(opened):
    feature = Feature(opened(SMALL, [planned(*ALL)]))
    feature.built()
    with state.change(*feature.where) as current:
        current["approved"]["CSV-1.4"] = "Minor | THE app SHALL sort. | unit"
    shown = feature.next()
    assert "CSV-1.4" in shown
    assert "/buildmax:cancel" in shown
    assert "buildmax:reviewer" not in shown
