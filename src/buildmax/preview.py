"""What comes after the review: the acceptance tests, the testing guide, the preview, and what the
user says about it. Only the hook in accept.py records that the user accepts."""

import re

from buildmax import branches, build, criteria, log, progress, scans, ship, show, spec, state
from buildmax.state import StateError, change

STEPS = """The acceptance tests passed. Now write the guide with which the user tests the preview: few steps, in the order in which a person walks through the feature. Together they cover: {names}. One step can cover several.

{criteria}

- Plain English for a product owner: what to do, then what they should see, with the exact words on the screen. Where you do not know them, look at: {files}
- For a tool, write each command to type between backticks, by its own name. The preview installs it, and the guide says how to begin.
- No step for what a person cannot see, or what tests prove better. Give that as `tested`, with the reason.
{old}
{command} <<'EOF'
do: Press "Download".
see: A file opens, with one line for each payment.
covers: CSV-1.1, CSV-1.2

tested: CSV-1.4
why: It needs 10,000 payments, which nobody enters by hand.
EOF

This checks the steps and opens the preview, which can take some minutes: run it in the background, without a timeout, end your turn, and read its output when it has ended."""
OPENED = """
The preview of {feature} is open: {url}
{where}

Tell the user in plain English: the link and where it opened, what was built, what was found and repaired and which tests changed, if anything. Then how to go on: check the steps in the guide on the page, press "Copy results", and paste them here. When something is wrong, they can also just say so here. `/buildmax:build` opens the preview again when it was closed. Then stop. Only the user can accept, by pasting the results."""


def after_review(common_dir, feature, lines, guide=None):
    """Return what comes next. `guide` is the text of the steps, once the main thread wrote them."""
    folder = spec.folder_of(common_dir, feature)  # It says when the branch is not in use.
    commit = scans.git(folder, "rev-parse", "HEAD").stdout.decode().strip()
    current = state.load(common_dir)[feature]
    approved, old = current["approved"], current.get("preview", {})
    serious = {
        name: part for name, part in approved.items() if part.startswith(("Critical |", "Major |"))
    }
    covers = serious or {name: part for name, part in approved.items() if "." in name}
    known = old.get("covers") == covers
    same = known and not branches.changed_code(common_dir, current, old["commit"], commit)
    # The user can also go on without a preview, when the app cannot be shown.
    if (same and old["outcome"] == "accepted") or any(
        "preview" in found.get("criteria", ())
        and build.is_let_pass(common_dir, feature, current, found)
        for found in current["review"]["findings"].values()
    ):
        return ship.go_on(common_dir, feature, folder)
    if same and not guide and show.is_open(old):
        said = f"The preview of {feature} is open, and waits for the user's results: {old['url']}"
        known = "finished" in current.get("progress", ())  # Then the user saw the block.
        return build.under("" if known else progress.finish(common_dir, feature), [said])
    build.refuse_uncommitted(folder)
    small = "small" in current  # It has no acceptance tests.
    progress.work(common_dir, feature, "preview", None if small else "the acceptance tests run")
    problems = criteria.check(common_dir, feature, folder, current)
    if problems:
        return _repair(common_dir, feature, problems)
    if not known:
        guide = guide or current.get("small")
    if guide:
        steps, tested = read_guide(guide, covers, approved)
        before = _still_passed(common_dir, current, commit) if old else []
        steps = [next((each for each in before if _same(each, step)), step) for step in steps]
    elif known:
        steps, tested = _still_passed(common_dir, current, commit), old["tested"]
    else:
        return _ask(feature, folder, covers, current)
    preview = {"commit": commit, "covers": covers, "steps": steps, "tested": tested}
    preview.update(number=old.get("number", 0) + 1, outcome=None, reached=commit, affected=[])
    progress.work(common_dir, feature, "preview", "the preview opens")
    try:
        url, where = show.show(common_dir, feature, folder, preview)
    except show.BrokenError as reason:
        show.close(common_dir, feature)
        return _repair(common_dir, feature, [("Critical", str(reason), ["preview"])])
    opened = OPENED.format(feature=feature, url=url, where=where)
    return build.under(progress.finish(common_dir, feature), [*lines, opened])


def _repair(common_dir, feature, problems):
    with change(common_dir, feature) as current:
        findings = current["review"]["findings"]
        _add_findings(findings, "ACC", problems)
    return build.next_steps(common_dir, feature)


def _add_findings(findings, kind, problems):
    """Record problems with a severity, a text and their criteria as findings, to be repaired."""
    before = {name for id in findings if id.startswith("ACC-") for name in findings[id]["criteria"]}
    number = 1 + max(
        (int(re.split(r"\D+", id)[1]) for id in findings if id.startswith(kind)), default=0
    )
    for each, (severity, text, names) in enumerate(problems, 1):
        found = {"text": f"{severity} | {' '.join(text.split())} | none", "criteria": names}
        # When the same criterion fails again, it is for the user to decide after two rounds.
        if kind != "ACC" or not before & set(names):
            found["fix"] = True
        findings[f"{kind}-{number}.{each}"] = found


def _ask(feature, folder, covers, current):
    """Ask the main thread for the steps, and name the code with the words on the screen."""
    base = branches.base_of(folder, feature, current)
    changed = scans.git(folder, "diff", "--name-only", base, "--", *scans.EDITED, f":!{spec.SPECS}")
    files = [
        name
        for name in changed.stdout.decode().splitlines()
        if not scans.TEST_FILE.search(name) and not name.endswith((".md", ".json"))
    ]
    again = "".join(
        f"\ndo: {step['do']}\nsee: {step['see']}\ncovers: {step['covers']}\n"
        for step in current.get("preview", {}).get("steps", ())
    )
    return STEPS.format(
        names=", ".join(covers),
        criteria="\n".join(f"- {name} | {part}" for name, part in covers.items()),
        files=", ".join(files[:20]),
        old=f"- Keep each of these that still fits:\n{again}" if again else "",
        command=f"{build.SCRIPT} steps {feature}",
    )


def read_guide(text, covers, approved):
    """Return the steps, and what only tests show. Refuse them when a criterion is left out."""
    steps, tested, problems, left = [], [], [], set(covers)
    for block in build.read_blocks(text, ("covers", "tested")):
        names = block["covers"] or block["tested"]
        problems += [f"{name} is not in the spec." for name in names if name not in approved]
        left -= set(names)
        wants = ("why",) if block["tested"] else ("do", "see")
        found = {key: block.get(key, "").strip() for key in wants}
        if not all(found.values()) or not names:
            problems.append(f"`{' '.join(names)}` needs {' and '.join(wants)}, and its criteria.")
        found["covers"] = ", ".join(names)
        if block["tested"]:
            tested.append(found)
        else:
            steps.append({**found, "mark": None})
    if left:
        problems.append(f"No step covers {', '.join(name for name in covers if name in left)}.")
    if not steps:
        problems.append("The user needs at least one step.")
    if problems:
        raise StateError("\n- ".join(["The guide has problems. Repair them:", *problems]))
    return steps, tested


def _still_passed(common_dir, current, commit):
    """Return the steps, where a pass stays only when what changed since cannot affect it."""
    old = current["preview"]
    changed = {name.rpartition(".")[0] for name in old["affected"]}

    def is_hit(step):
        return any(name.rpartition(".")[0] in changed for name in step["covers"].split(", "))

    unclear = branches.changed_code(common_dir, current, old["reached"], commit) or (
        changed and not any(map(is_hit, old["steps"]))
    )
    return [
        {**step, "mark": None if unclear or is_hit(step) or step["mark"] != "passed" else "passed"}
        for step in old["steps"]
    ]


def _same(step, other):
    return all(step[key] == other[key] for key in ("do", "see", "covers"))


# What the user says about the preview


def take_results(common_dir, feature, commit, marks):
    """Record the user's mark and comment for each step. `marks` is None when all steps passed."""
    with change(common_dir, feature) as current:
        preview = current.get("preview")
        if current["step"] != "build" or not preview:
            raise StateError(f"There is no preview of {feature} to accept.")
        if preview["outcome"]:
            raise StateError(f"The results of this preview are in already: {preview['outcome']}.")
        if not preview["url"]:  # The command that opens it works in the background.
            raise StateError(f"The new preview of {feature} is not open yet. Wait until it is.")
        if commit and not preview["commit"].startswith(commit):
            raise StateError(
                f"These results are of an older preview, so nothing was recorded. The newest one is "
                f"{preview['commit'][:12]}: {preview['url']}"
            )
        steps, comments = preview["steps"], []
        for number, step in enumerate(steps, 1):
            mark, comment = ("passed", "") if marks is None else marks.get(number, ("", ""))
            if mark in ("passed", "failed"):
                step.update(mark=mark, comment=comment)
            if comment:
                comments.append(f"Step {number}, {mark}: {comment}")
        failed = [step for step in steps if step["mark"] == "failed"]
        missing = [str(number) for number, step in enumerate(steps, 1) if not step["mark"]]
        if failed:
            _report(current, [(_story(step), step["covers"].split(", ")) for step in failed])
        elif not missing:
            preview["outcome"] = "accepted"
        outcome, commit = preview["outcome"], preview["commit"]
    if outcome:
        show.close(common_dir, feature)
    then = f"Next: {build.begin(common_dir, feature)}" if outcome else ""
    shown = {
        "accepted": f"The user accepted {feature}, which is the go-ahead to ship it. It goes live when "
        f"the last checks pass. {then}",
        "failed": f"Failed steps that go back to the build: {len(failed)}. {then}",
        None: f"The results are recorded, and nothing is accepted yet. Not checked: step "
        f"{', '.join(missing)}. The preview stays open: {preview['url']}",
    }[outcome]
    passed = "failed" if failed else "warning" if missing else "passed"
    detail = "\n".join([shown.split(". ")[0], *comments])
    log.add(common_dir, feature, "accept preview", passed, detail, commit=commit)
    return "\n".join([shown, *(["The user's comments:", *comments] if comments else [])])


def take_trouble(common_dir, feature, words):
    """Send what the user says is wrong back to the build, as a failed step."""
    if not words.strip():
        raise StateError("Say on stdin what is wrong, in the user's own words.")
    with change(common_dir, feature) as current:
        if current["step"] != "build" or not current.get("preview"):
            raise StateError(f"There is no preview of {feature} to say something about.")
        names = [
            name for name in re.findall(r"[A-Z][\w-]*\.\d+", words) if name in current["approved"]
        ]
        _report(current, [(f"The user says about the preview: {words}", names)])
    show.close(common_dir, feature)
    log.add(common_dir, feature, "accept preview", "failed", words)
    return build.next_steps(common_dir, feature)


def _story(step):
    says = step["comment"] or "It does not work."
    return f"The user did this: {step['do']} They should see: {step['see']} They say: {says}"


def _report(current, problems):
    current["preview"]["outcome"] = "failed"
    approved = current["approved"]

    def severity(names):
        serious = any(approved.get(name, "").startswith("Critical") for name in names)
        return "Critical" if serious else "Major"

    found = [
        (severity(names), f"{text} It is about {', '.join(names)}." if names else text, names)
        for text, names in problems
    ]
    _add_findings(current["review"]["findings"], "TRY", found)
