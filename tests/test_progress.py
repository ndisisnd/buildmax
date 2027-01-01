import re
import subprocess
import sys
from pathlib import Path

import pytest

from buildmax import build, helper, log, preview, progress, review, state

NAMES = ("CSV-1.1", "CSV-1.2", "CSV-2.1")
BUILDING = {"status": "building", "branch": "csv", "base": "x", "after": []}


class Feature:
    """A feature in the saved state, and a clock that the test moves."""

    def __init__(self, common_dir):
        self.common_dir, self.where, self.now = common_dir, (common_dir, "csv"), 1000.0
        state.create(*self.where)

    def building(self, *built, criteria=NAMES, **more):
        """Have these criteria built, and one ticket for all."""
        approved = {"objective": "x", **{id: f"Major | {id} SHALL | unit" for id in criteria}}
        with state.change(*self.where) as current:
            current.update(step="build", approved=approved, tickets={"T1": self.ticket(*criteria)})
            current.update(built={id: approved[id] for id in built}, **more)

    def ticket(self, *criteria, **more):
        return {**BUILDING, "criteria": list(criteria), **more}

    def set(self, **values):
        with state.change(*self.where) as current:
            current.update(values)

    def build_all(self):
        with state.change(*self.where) as current:
            build.finish_ticket(current, "T1")

    def look(self):
        """Return the block as the timer would show it now."""
        with state.change(*self.where) as current:
            return progress._block("csv", current).split("\n")


@pytest.fixture
def csv(repo, monkeypatch):
    feature = Feature(repo.common_dir)
    monkeypatch.setattr(progress.time, "time", lambda: feature.now)
    return feature


def block(shown):
    """Return the lines of the block in what a stage script prints."""
    found = re.search(r"^[▓░]{20}  .*(?:\n.+)*", shown, re.MULTILINE)
    return found[0].split("\n") if found else None


def percent(lines):
    bar, number = re.fullmatch(r"(▓*░*)  (\d+)%", lines[0]).groups()
    assert len(bar) == 20
    assert bar.count("▓") == int(number) * 20 // 100
    return int(number)


def finding(**more):
    return {"text": "Major | It breaks. | none", "criteria": [], **more}


def test_a_spec_from_its_start_until_it_is_sound(csv):
    assert block(progress.work(*csv.where, "written")) == [
        "▓▓▓▓▓▓░░░░░░░░░░░░░░  33%",
        "Spec: csv, 0 min",
        "Done: the feature is open.",
        "Now: Claude writes the spec.",
        "Next: the check of the spec.",
    ]
    csv.now += 125
    assert (
        block(progress.work(*csv.where, "sound")) is None
    )  # Only the start and the timer show one.
    assert csv.look()[1:4] == [
        "Spec: csv, 2 min",
        "Done: the spec is written.",
        "Now: Claude repairs the spec.",
    ]
    done = block(progress.finish(*csv.where))
    assert done == [
        "▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓  100%",
        "Spec: csv, 2 min",
        "Done: the spec is sound.",
        "Next: the build, once you have approved the spec.",
    ]
    csv.now += 600
    assert block(progress.finish(*csv.where)) == done


def test_a_build_counts_its_criteria_the_review_and_the_preview(csv):
    csv.building("CSV-1.1")
    assert block(progress.work(*csv.where)) == [
        "▓▓▓▓░░░░░░░░░░░░░░░░  20%",
        "Build: csv, 0 min",
        "Done: 1 of 3 criteria are built.",
        "Now: CSV-1.2 and CSV-2.1 wait for a helper.",
        "Next: the review, then the preview.",
    ]
    csv.building(*NAMES)
    csv.build_all()
    assert percent(csv.look()) == 60
    assert csv.look()[3:] == ["Next: the review, then the preview."]
    progress.work(*csv.where, "preview", "the acceptance tests run")
    assert csv.look() == [
        "▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓░░░░  80%",
        "Build: csv, 0 min",
        "Done: 3 of 3 criteria are built and reviewed.",
        "Now: the acceptance tests run.",
        "Next: your test of the preview.",
    ]
    end = block(progress.finish(*csv.where))
    assert percent(end) == 100
    assert end[2:] == [
        "Done: 3 of 3 criteria are built and reviewed. The preview is open.",
        "Next: you test the preview. It ships when you accept.",
    ]


def test_helpers_of_several_tickets_are_named_and_a_stopped_one_is_not_at_work(csv):
    many = [f"CSV-1.{number}" for number in range(1, 6)]
    csv.building(criteria=many)
    begun = [f"{id} None" for id in many]
    tickets = {
        "T1": csv.ticket(*many[:2], begun=begun[:2]),
        "T2": csv.ticket(*many[2:4], begun=begun[2:4]),
        "T3": csv.ticket(many[4], begun=begun[4:], stopped="3 tries failed."),
    }
    csv.set(tickets=tickets)
    progress.work(*csv.where)
    assert csv.look()[3:] == [
        "Now: 2 helpers work on CSV-1.1, CSV-1.2 and 2 more.",
        "Next: your decision about T3.",
    ]


def test_the_bar_waits_while_findings_are_repaired(csv):
    csv.building(*NAMES)
    csv.build_all()
    progress.work(*csv.where, "preview", "the preview opens")
    assert percent(csv.look()) == 80

    texts = {id: finding(fix=True) for id in ("ACC-1.1", "ACC-1.2")}
    csv.set(review={"rounds": 1, "findings": texts})
    repair = csv.ticket("ACC-1.1", "ACC-1.2", begun=["ACC-1.1 None", "ACC-1.2 None"])
    csv.set(tickets={"T1": csv.ticket(status="done"), "R1": repair})
    progress.work(*csv.where)
    assert csv.look() == [
        "▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓░░░░  80%",
        "Build: csv, 0 min",
        "Done: 3 of 3 criteria are built. Settled findings: 0 of 2.",
        "Now: a helper repairs ACC-1.1 and ACC-1.2.",
        "Next: the review, then the preview.",
    ]
    with state.change(*csv.where) as current:
        build.finish_ticket(current, "R1", ["ACC-1.1"])
        current["approved"]["CSV-3.1"] = "Major | one more SHALL | unit"  # The spec grew.
    assert percent(csv.look()) == 80
    assert csv.look()[2] == "Done: 3 of 4 criteria are built. Settled findings: 1 of 2."


def test_a_small_change_has_no_review(csv):
    csv.building(criteria=["FIX-1.1"], small="do: x", review={"rounds": 0, "findings": {}})
    start = block(progress.work(*csv.where))
    assert (percent(start), start[1], start[4]) == (0, "Build: csv, 0 min", "Next: the preview.")
    csv.build_all()
    progress.work(*csv.where, "preview", "the acceptance tests run")
    assert percent(csv.look()) == 50
    assert csv.look()[2] == "Done: 1 of 1 criteria are built."


def test_the_clock_stops_while_a_build_waits_for_the_user(csv):
    csv.building("CSV-1.1", "CSV-1.2")
    progress.work(*csv.where)
    csv.now += 60
    shown = block(progress.wait(*csv.where, "your decision about T1"))
    assert shown == [
        "▓▓▓▓▓▓▓▓░░░░░░░░░░░░  40%",
        "Build: csv, 1 min",
        "Done: 2 of 3 criteria are built.",
        "Now: buildmax waits for your decision about T1.",
        "Next: the review, then the preview.",
    ]
    csv.now += 6000
    assert csv.look() == shown
    assert block(progress.work(*csv.where)) is None  # The same stage goes on.
    csv.now += 60
    assert csv.look()[1] == "Build: csv, 2 min"


def test_only_what_waits_for_the_user_is_their_decision(csv):
    csv.building(*NAMES)
    findings = {
        "REV-1.1": finding(accepted="it is rare"),
        "REV-2.1": finding(),
        "SEC-1.1": finding(waits=True),
        "INT-1.1": finding(fix=True),
    }
    merged = csv.ticket(status="done", stopped="Its branch is gone.")
    csv.set(review={"rounds": 2, "findings": findings}, tickets={"T1": merged})
    progress.work(*csv.where)
    assert csv.look()[2:] == [
        "Done: 3 of 3 criteria are built. Settled findings: 1 of 4.",
        "Now: INT-1.1 waits for a helper.",
        "Next: your decision about REV-2.1 and SEC-1.1.",
    ]


def test_ship_begins_at_the_acceptance_and_a_repair_stays_in_it(csv):
    csv.building(*NAMES, preview={"outcome": None})
    csv.build_all()
    progress.finish(*csv.where)
    csv.set(preview={"outcome": "accepted"})
    assert block(progress.work(*csv.where, "checks", "the last checks run")) == [
        "░░░░░░░░░░░░░░░░░░░░  0%",
        "Ship: csv, 0 min",
        "Done: you accepted the preview.",
        "Now: the last checks run.",
        "Next: the changelog entry, then the merge.",
    ]
    progress.work(*csv.where, "entry")
    assert percent(csv.look()) == 20
    begun = csv.ticket("MRG-1.1", begun=["MRG-1.1 None"])
    csv.set(review={"rounds": 1, "findings": {"MRG-1.1": finding(fix=True)}})
    csv.set(tickets={"T1": csv.ticket(status="done"), "R1": begun})
    progress.work(*csv.where)
    assert percent(csv.look()) == 20
    assert csv.look()[1:4] == [
        "Ship: csv, 0 min",
        "Done: you accepted the preview.",
        "Now: a helper repairs MRG-1.1.",
    ]
    csv.set(step="ship", tickets={})
    for step, number in (("live", 60), ("tried", 80)):
        progress.work(*csv.where, step)
        assert percent(csv.look()) == number
    assert percent(block(progress.finish(*csv.where))) == 100


def test_a_changed_spec_or_a_refused_preview_is_a_build_again(csv):
    csv.building(*NAMES, preview={"outcome": "accepted"})
    progress.work(*csv.where, "checks")
    csv.set(preview={"outcome": "failed"})
    assert block(progress.work(*csv.where))[1] == "Build: csv, 0 min"
    progress.finish(*csv.where)
    again = block(progress.work(*csv.where))
    assert (percent(again), again[1]) == (60, "Build: csv, 0 min")

    csv.building("CSV-1.1", preview={"outcome": "accepted"})
    assert percent(block(progress.finish(*csv.where))) == 100
    assert csv.look()[1] == "Build: csv, 0 min"


def test_what_a_script_did_is_not_shown_after_it_was_killed(csv):
    code = """
import sys
from buildmax import progress
progress.work(sys.argv[1], "csv", "checks", "the last checks run")
"""
    csv.building(*NAMES, preview={"outcome": "accepted"})
    subprocess.run([sys.executable, "-c", code, csv.common_dir], check=True)
    assert [line.split(":")[0] for line in csv.look()[1:]] == ["Ship", "Done", "Next"]


def test_the_block_reads_what_the_real_scripts_save(opened):
    made = opened(tickets=None)

    def look():
        with state.change(*made.where) as current:
            return progress._block("feature", current).split("\n")

    progress.work(*made.where)
    helper.begin(made.work("T1", "CSV-1.1"), "brief")
    assert look()[3] == "Now: a helper works on CSV-1.1."
    with state.change(*made.where) as current:
        build.finish_ticket(current, "T1")
    commit = re.search(r"report feature (\w+)", review.brief(*made.where))[1]
    assert look()[3:] == ["Now: the reviewer looks at the code, in round 1.", "Next: the preview."]
    review.report(*made.where, commit, "none")
    assert look()[2:] == [
        "Done: 3 of 3 criteria are built.",
        "Next: the preview.",
    ]
    with state.change(*made.where) as current:
        step = {"do": "x", "see": "y", "covers": "CSV-1.1", "mark": None}
        current["preview"] = {"commit": commit, "outcome": None, "url": "", "steps": [step]}
        current["preview"].update(process=None, folder="/none", number=1)
    preview.take_results(*made.where, commit, None)
    assert block(progress.work(*made.where, "checks"))[1] == "Ship: feature, 0 min"


def test_a_fault_never_reaches_the_stage(csv):
    def call_all(*where):
        return progress.work(*where), progress.wait(*where, "you"), progress.finish(*where)

    assert call_all(csv.common_dir, "gone") == ("", "", "")
    before = state.load(csv.common_dir)
    assert progress.work(*csv.where, "no such step") == ""
    assert state.load(csv.common_dir) == before
    assert "no such step" in log.rows(*csv.where)[-1]["detail"]
    Path(csv.common_dir, "buildmax/state.json").write_text("{")
    assert call_all(*csv.where) == ("", "", "")
