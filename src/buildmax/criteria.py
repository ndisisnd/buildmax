"""The acceptance tests: do the tests that carry the IDs of the approved spec pass on the feature?"""

import re

from buildmax import build, checks, helper, results, run_tests, scans


def check(common_dir, feature, folder, current):
    """Run and log only those tests. Return the severity, text and criteria of each problem."""
    if "small" in current:  # It has no spec to compare with.
        return []
    accepted = {  # By the user, who said why.
        name
        for id, found in current["review"]["findings"].items()
        if id.startswith("ACC-") and build.is_let_pass(common_dir, feature, current, found)
        for name in found["criteria"]
    }
    parts = {name: part.split(" | ") for name, part in current["approved"].items() if "." in name}
    parts = {name: part for name, part in parts.items() if part[0] != "Retired"}
    need = [name for name, part in parts.items() if part[-1] != "none" and name not in accepted]
    prefix = next(iter(parts)).split("-")[0]
    ids = "".join(f"[{letter}{letter.lower()}]" for letter in prefix) + r"[\W_]\d+[\W_]\d"
    tracked = sorted(run_tests.tracked(folder))
    texts = {file: scans.read(folder, file) for file in tracked if scans.TEST_FILE.search(file)}
    texts = {file: text for file, text in texts.items() if re.search(ids, text)}
    problems = {}  # The criteria by what is wrong, because one mistake can break many tests.

    def run():
        found = run_tests.run_files(folder, list(texts), ids) if texts else {}
        failed = [test for test, reason in found.items() if reason]
        again = run_tests.run_files(folder, list(texts), ids) if failed else {}
        flaky = [test for test in failed if test in again and not again[test]]
        found.update(dict.fromkeys(flaky))
        says = {}
        for name in parts:
            says[name], why = _judge(name, found, texts) if name in need else ("not tested", None)
            if why:
                problems.setdefault(why, []).append(name)
        detail = "; ".join(f"{name} {said}" for name, said in says.items())
        if flaky:
            detail += f"; flaky: {', '.join(' > '.join(test) for test in flaky)}"
        return "failed" if problems else "flaky" if flaky else "passed", detail

    installed = [checks.versions(part, folder) for part in checks.parts_of(folder)]
    results.run_check(
        common_dir,
        feature,
        "acceptance tests",
        run,
        worktree=folder,
        files=[*tracked, *(file for files, _ in installed for file in files)],
        settings=[ids, {name: current["approved"][name] for name in need}],
        tool_version=[version for _, version in installed],
        reusable=all(version for _, version in installed),
    )
    return [
        (min(parts[name][0] for name in names), f"{', '.join(names)}: {why}", names)
        for why, names in problems.items()
    ]  # Critical comes before Major, also in the alphabet.


def _judge(name, found, texts):
    """Return what the tests say about one criterion, and the problem when there is one."""
    hits = [reason for test, reason in found.items() if helper.carries(" > ".join(test), name)]
    loading = [reason for test, reason in found.items() if test[1] in ("loading", test[0])]
    if not hits and None in loading:
        # A test command that buildmax does not know gives no names, only that all passed.
        hits = [None for text in texts.values() if helper.carries(text, name)]
    if any(hits):
        return "failed", f"its test fails. {run_tests.short(next(filter(None, hits)))}"
    if hits:
        return "passed", None
    broken = next(filter(None, loading), None)
    if broken:
        return "without a test", f"no test with this ID passes. {run_tests.short(broken)}"
    return "without a test", (
        "no test has this ID in its name. Put it in the name of a test that proves this already, or "
        "else write one."
    )
