"""The part of a ticket that one helper does, in the folder where it happens."""

import difflib
import os
import subprocess

from buildmax import branches, build, run_tests, scans, state
from buildmax.state import StateError, change


class Work:
    def __init__(self, common_dir, feature, ticket_id, names=()):
        self.common_dir, self.feature, self.id = common_dir, feature, ticket_id
        current = state.load(common_dir)[feature]
        self.ticket = current["tickets"].get(ticket_id)
        if not self.ticket or self.ticket["status"] != "building" or self.ticket.get("stopped"):
            why = (self.ticket or {}).get("stopped") or "It is finished, cancelled or not started."
            raise StateError(
                f"Nobody works on ticket {ticket_id} now. Stop, and report this. {why}"
            )
        unknown = set(names) - set(self.ticket["criteria"])
        if unknown:
            raise StateError(f"Not in ticket {ticket_id}: {', '.join(sorted(unknown))}.")
        left = build.to_build(current)
        self.criteria = {
            name: left[name] for name in names or self.ticket["criteria"] if name in left
        }
        self.small = "small" in current
        found = current.get("review", {}).get("findings", {})
        self.findings = {name: found[name] for name in self.criteria if name in found}
        self.whole = self.ticket["branch"] == feature
        self.large = self.ticket["size"] == "large"
        self.folder = branches.ticket_folder(common_dir, self.ticket["branch"])
        self.since = self.git("merge-base", "HEAD", f"refs/heads/{feature}").strip()

    @property
    def turn(self):
        return self.ticket.get("turn")

    def git(self, *args, ok=(0,), **more):
        result = subprocess.run(
            ["git", "-c", "core.quotepath=off", *args],
            cwd=self.folder,
            check=False,
            capture_output=True,
            text=True,
            **more,
        )
        if result.returncode not in ok:
            raise StateError(f"Git could not do this. {result.stderr.strip()}")
        return result.stdout

    def save(self, **values):
        with change(self.common_dir, self.feature) as current:
            current["tickets"][self.id].update(values)
        self.ticket.update(values)

    def unproven(self):
        """Return the criteria with a test level, of which no test was seen failing."""
        return build.unproven(self.ticket, self.criteria)

    def read(self, file):
        return scans.read(self.folder, file)

    def changed_files(self):
        return sorted(run_tests.changed_files(self.folder, self.since))

    def hashes(self, files):
        """Return git's hash of each file that is there. Git keeps the text under that hash."""
        there = [file for file in files if os.path.isfile(os.path.join(self.folder, file))]
        found = self.git("hash-object", "-w", "--", *there).split() if there else []
        return dict(zip(there, found))

    def changed_tests(self):
        """Return the test files that are not as they were when they failed."""
        tests = self.ticket.get("tests", {})
        now = self.hashes(tests)
        return [file for file, found in tests.items() if now.get(file) != found]

    @property
    def merging(self):
        """Whether the ticket resolves a conflict with the main branch."""
        return bool(branches.head_of(self.folder, "MERGE_HEAD"))

    def code(self):
        """Return what stands for the work as it is now."""
        files = self.changed_files()
        return {**dict.fromkeys(files), **self.hashes(files)}

    def passes(self, check):
        """Return whether the user let this very code past this check."""
        passed = self.ticket.get("passes", {}).get(check)
        return bool(passed) and passed["code"] == self.code()

    def refuse(self, check, problem, error=StateError):
        """Stop for this problem. The user can let the code pass, as it is now."""
        self.save(gate={"name": check, "names": list(self.criteria), "code": self.code()})
        raise error(problem)

    def note_change(self, files, why):
        """Keep for the user's summary which tests changed after they failed."""
        self.save(changes=[*self.ticket.get("changes", []), f"{', '.join(files)}. {why}"])

    def change_of(self, file):
        """Return what changed in a test since it failed."""
        before = self.git("cat-file", "blob", self.ticket["tests"][file]).splitlines()
        now = self.read(file).splitlines()
        return "\n".join(difflib.unified_diff(before, now, f"{file} before", file, lineterm=""))
