"""Runs the tests that a change can affect, or all of them:

    run_tests.py [all | COMMIT]

Without an argument, the change is all work of the ticket whose folder this is, committed or not.
Vitest itself knows which tests a change affects. pytest does not, so for Python the imports of
the project are followed here. Any other test command always runs whole.
"""

import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from xml.etree import ElementTree

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import checks, scans, state

TIMEOUT = 600  # Seconds.
# A command that ends with one of these two takes more arguments at its end.
RUNNER = re.compile(r"(?:^|[\s/])(vitest|pytest)(?:\s[^;&|]*)?$")
PACKAGE_SCRIPT = re.compile(r"(npm|pnpm|yarn|bun) (run )?test$")
# The files whose links to the tests are known. A change to any other can affect every test.
LINKED = {
    "vitest": (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".css"),
    "pytest": (".py",),
}
NEW = ("ls-files", "-z", "-o", "--exclude-standard")
DOCS = re.compile(r"docs/|(.*/)?(README|CHANGELOG|LICENSE)(\.md)?$")
IMPORT = re.compile(
    r"^[ \t]*(?:from[ \t]+([\w.]+)[ \t]+)?import[ \t]*(\([^)]*\)|(?:\\\n|[^\n])*)", re.MULTILINE
)
# Text such as "src/app/cli.py" or "app.main:app", by which a test can start code.
NAMED = re.compile(r"""["']([\w.:/-]*[./][\w.:/-]*)["']""")
# pytest loads this from a temporary folder. The other way round, a test that needs what an earlier
# one left behind fails, and is found without an extra run.
PLUGIN = """
import re
ENDS, TESTS, REVERSE, NAMES = {!r}, {!r}, {!r}, {!r}

def pytest_ignore_collect(collection_path):
    if ENDS is not None and collection_path.is_file():
        return None if str(collection_path).endswith(ENDS) else True

def pytest_collection_modifyitems(items):
    if TESTS:
        items[:] = [item for item in items if key(item.nodeid) in TESTS]
    if NAMES:
        items[:] = [item for item in items if re.search(NAMES, item.nodeid)]
    if REVERSE:
        items.reverse()

def key(nodeid):
    path, _, rest = nodeid.partition("::")
    test, bracket, values = rest.partition("[")
    *classes, name = test.split("::")
    module = path[: -len(".py")].replace("/", ".")
    return ".".join([module, *classes]), name + bracket + values
"""


def run_tests(root, since=None):
    """Run the tests related to what changed since a commit, or without one the full suite.

    Return whether nothing stops the work, and what to show.
    """
    commit = checks.Commit(root)
    try:
        with open(os.path.join(root, ".cook", "stack.lock.json"), encoding="utf-8") as file:
            parts = json.load(file)["parts"]
    except FileNotFoundError:
        raise state.StateError(
            "This project has no recorded tools, so it is not known how its tests run. "
            "Type /buildmax:setup first, and commit what it adds."
        ) from None
    files = tracked(root)
    changed = None
    if since:
        changed = changed_files(root, since)
        if not changed:
            return True, "Nothing changed that a test can depend on, so no test ran."
    roots = [part["root"] for part in parts]
    tested = [part for part in parts if part.get("commands", {}).get("test")]
    if not tested:
        return True, "This project has no test command, so no test ran."

    def run(part):
        mine = changed and [file for file in changed if _home(file, roots) in (part["root"], None)]
        return _run_part(commit, part, files, since, changed, mine)

    with ThreadPoolExecutor() as pool:
        ran = list(pool.map(run, tested))
    passed = all(passed for passed, _ in ran)
    hints = [] if passed else _missing_files(commit, roots)
    return passed, "\n".join([*(shown for _, shown in ran if shown), *hints])


def tracked(root):
    """Return all files of the project, also new ones, without the documentation."""
    return _files(root, *NEW, "-c")


def run_files(root, files, names=None):
    """Run only the tests in these files, for projects where that is known. Others run them all.

    With the pattern `names`, only the tests run whose name fits it.

    Return the reason for each test that failed, and None for each that passed. A file that did
    not load has its own name twice, or the name "loading".
    """
    found = {}
    for part in checks.parts_of(root):
        if part["commands"].get("test"):
            suite = Suite(root, part)
            folder = "" if part["root"] == "." else f"{part['root']}/"
            suite.since, suite.names = "these files", names
            suite.files = [file for file in files if file.startswith(folder)]
            if suite.files:
                code, tests, output = suite.run()
                if not tests and (code or not suite.runner):
                    tests = {(suite.command, "loading"): output if code else None}
                found.update(tests)
    return found


def changed_files(root, since):
    """Return what changed since a commit, committed or not, without the documentation."""
    changed = _files(root, "diff", "-z", "--name-only", "--no-renames", since)
    return sorted(changed | _files(root, *NEW))


def _files(root, *args):
    """Return the files that git names, without the documentation."""
    result = scans.git(root, *args)
    if result.returncode:
        raise state.StateError(f"Git could not find out what changed: {result.stderr.decode()}")
    names = result.stdout.decode(errors="surrogateescape").split("\0")[:-1]
    return {name for name in names if not DOCS.match(name)}


def _home(file, roots):
    """Return the innermost part of the project that a file is in."""
    homes = [root for root in roots if root == "." or file.startswith(f"{root}/")]
    return max(homes, key=lambda root: (root != ".", len(root)), default=None)


def _run_part(commit, part, files, since, changed, mine):  # noqa: PLR0913, PLR0917
    """Run and log the tests of one part. `mine` are the changed files that belong to it."""
    root = part["root"]
    label = "" if root == "." else f"{root}: "
    suite = Suite(commit.root, part)
    chosen, why = None, ""
    if changed is not None:
        whole = [file for file in mine if not suite.is_linked(file)]
        if not suite.runner:
            if not mine:
                return True, ""
            why = "All tests ran, because buildmax cannot choose tests for this kind of project."
        elif whole:
            why = f"All tests ran, because a change to {whole[0]} can affect every test."
        else:
            suite.since, chosen = since, changed
            if suite.runner == "pytest":
                chosen = sorted(importers(commit.root, files | set(changed), changed))
                suite.files = chosen
    shown = []

    def check():
        outcome, detail, text = suite.check()
        shown.extend(filter(None, (text, why)))
        return outcome, detail, {"unstable": list(unstable())} if suite.unstable else {}

    installed, version = checks.versions(part, commit.root)

    def unstable():
        for kind, test in suite.unstable:
            file = max((file for file in files if is_in(test, file)), key=len, default="")
            content = scans.git(commit.root, "hash-object", "--", file).stdout.decode().strip()
            yield [kind, " > ".join(test), file, content]

    row = commit.run(
        "tests" if root == "." else f"tests {root}",
        check,
        files=[*files, *installed],
        settings=[suite.command, chosen],
        tool_version=version,
        reusable=bool(version and suite.runner),
    )
    if row["outcome"] == "reused":
        shown = [f"These tests passed before on the same files ({row['saved_seconds']} s saved)."]
    return row["outcome"] != "failed", label + "\n".join(shown)


def importers(root, files, changed):
    """Return the changed Python files, and all that import them, directly or through others.

    A name can fit several files. Then all of them count, so that rather too many tests run.
    """
    files = [file for file in files if file.endswith(".py")]
    modules = {}  # The files by each name that they can have: src.app.db, app.db and db.
    for file in files:
        names = module(file).split(".")
        for start in range(len(names)):
            modules.setdefault(".".join(names[start:]), set()).add(file)
    users = {}
    for file in files:
        for name in _imports(root, file):
            steps = name.split(".")
            for end in range(1, len(steps) + 1):  # An import of a.b also runs a.
                for used in modules.get(".".join(steps[:end]), ()):
                    users.setdefault(used, set()).add(file)
        folder, name = os.path.split(file)
        if name in ("conftest.py", "__init__.py"):  # They run for all that is in their folder.
            inside = (other for other in files if other.startswith(folder and f"{folder}/"))
            users.setdefault(file, set()).update(inside)
    found, waiting = set(), {file for file in changed if file.endswith(".py")}
    while waiting:
        file = waiting.pop()
        found.add(file)
        waiting |= users.get(file, set()) - found
    return found


def module(file):
    return re.sub(r"(/__init__)?\.py$", "", file).replace("/", ".")


def is_in(test, file):
    """Return whether a test that the report names is in this file."""
    name = module(file)
    return f".{name}.".endswith(f".{module(test[0])}.") or name in test[0]


def _imports(root, file):
    """Yield the names of all modules that a file could load.

    It reads text and not syntax, because the project's Python can be newer than this one.
    """
    try:
        with open(os.path.join(root, file), encoding="utf-8", errors="replace") as opened:
            text = opened.read()
    except OSError:  # It is deleted.
        return
    for base, names in IMPORT.findall(text):
        level = len(base) - len(base.lstrip("."))
        folder = file.split("/")[:-level] if level else []
        start = ".".join([*folder, base[level:]]).strip(".")
        yield start
        for name in re.findall(r"[\w.]+", names):
            yield f"{start}.{name}" if start else name
    for name in NAMED.findall(text):
        yield re.sub(r"\.py$", "", name).replace("/", ".").replace(":", ".").strip(".")


class Suite:
    """The tests of one part of the project."""

    def __init__(self, root, part):
        self.root, self.part = root, part
        self.folder = os.path.normpath(os.path.join(root, part["root"]))
        self.command = part["commands"]["test"]
        if PACKAGE_SCRIPT.match(self.command):
            with open(os.path.join(self.folder, "package.json"), encoding="utf-8") as file:
                scripts = json.load(file).get("scripts", {})
            if RUNNER.search(scripts.get("test", "")) and "pretest" not in scripts:
                self.command = scripts["test"]
        found = RUNNER.search(self.command)
        self.runner = found and found[1]
        self.since = None  # With a commit, only the related tests run.
        self.unstable = []  # The flaky and dependent tests of the last check, with their kind.
        self.files = None  # For pytest: the only files to look for tests in.
        self.names = None  # A pattern for the only tests to run.

    def is_linked(self, file):
        """Return whether the runner, or `importers`, knows which tests this file can affect."""
        if self.runner == "vitest" and not os.path.exists(os.path.join(self.root, file)):
            return False
        return file.endswith(LINKED.get(self.runner, ())) and ".config." not in file

    def check(self):
        """Return the outcome, the detail for the log, and the text to show."""
        code, tests, output = self.run()
        if code is None:
            minutes = round(TIMEOUT / 60)
            return "failed", "", f"The tests did not finish in {minutes} minutes.\n{short(output)}"
        failed = {test: reason for test, reason in tests.items() if reason}
        if code and not failed and (tests or self.runner != "pytest" or code != 5):
            return "failed", "", f"The test run failed:\n{short(output)}"
        if not tests and self.runner:
            return "no tests", "", "No test depends on what changed." if self.since else "No tests."
        if not self.runner:
            return "passed", "", "The tests passed."
        count = f"{len(tests)} test{'' if len(tests) == 1 else 's'}"
        if not failed:
            return "passed", count, f"{count} passed."
        # What passes by itself was flaky. What only passes after others in its file needs them.
        flaky = self._passing(failed, failed)
        still = [test for test in failed if test not in flaky]
        dependent = self._passing(still) if still else []
        broken = [test for test in still if test not in dependent]
        self.unstable = [
            *(("dependent", test) for test in dependent),
            *(("flaky", test) for test in flaky),
        ]
        kinds = {"failed": broken, "dependent": dependent, "flaky": flaky}
        kinds = {kind: list(map(" > ".join, names)) for kind, names in kinds.items() if names}
        detail = "; ".join([count, *(f"{kind}: {', '.join(kinds[kind])}" for kind in kinds)])
        lines = [f"{len(broken)} of {count} failed." if broken else f"{count} passed in the end."]
        for test in broken[:10]:
            lines += ["", " > ".join(test), short(failed[test])]
        if broken[10:]:
            lines += ["", f"And {len(broken) - 10} more."]
        if flaky:
            lines.append(
                "These failed, and passed when run again by themselves. They are flaky, or another "
                f"test disturbs them: {', '.join(kinds['flaky'])}"
            )
        if dependent:
            lines.append(
                "These pass only after another test in their file. Make each test prepare what it "
                f"needs: {', '.join(kinds['dependent'])}"
            )
        return next(iter(kinds)), detail, "\n".join(lines)

    def _passing(self, tests, only=()):
        """Run the files of these tests again as they are written, and return the ones that pass."""
        _, results, _ = self.run(tests, only)
        return [test for test in tests if results.get(test, "It did not run.") is None]

    def run(self, again=(), only=()):
        """Run the tests, or only the files of the tests `again`, and in them the tests `only`.

        Return the exit code, or None when it took too long; the reason for each test that failed,
        and None for each that passed; and the output.
        """
        env = checks.environment(self.part, self.root)
        with tempfile.TemporaryDirectory() as temp:
            report = os.path.join(temp, "report.xml")
            args = []
            if self.runner == "vitest":
                args = self._vitest(report, again, only)
            elif self.runner == "pytest":
                args = self._pytest(report, again, only)
                with open(os.path.join(temp, "buildmax_order.py"), "w", encoding="utf-8") as file:
                    # As text that runs, it does not count in the coverage of the project.
                    file.write(f"exec({self._plugin(again, only)!r})")
                env["PYTHONPATH"] = os.pathsep.join(filter(None, [temp, env.get("PYTHONPATH")]))
            command = " ".join([self.command, *map(shlex.quote, args)])
            code, output = run_command(command, self.folder, {**env, "NO_COLOR": "1"}, temp)
            return code, read_report(report), output

    def _vitest(self, report, again, only):
        mixed = "false" if again else "true"
        args = ["--run", "--passWithNoTests", "--reporter=junit", f"--outputFile.junit={report}"]
        args.append(f"--sequence.shuffle.tests={mixed}")
        if self.since or again:
            args.append("--coverage.enabled=false")  # Its target is meant for all tests.
        if again:
            args += sorted({file for file, _ in again})
        elif self.files:
            args += [
                os.path.relpath(os.path.join(self.root, file), self.folder) for file in self.files
            ]
        elif self.since:
            args.append(f"--changed={self.since}")
        if only:
            # The report puts > between the names of a group and its test, where -t has a space.
            names = (_pattern(name).replace(" > ", "( > | )") for _, name in only)
            args += ["-t", f"^({'|'.join(names)})$"]
        elif self.names:
            args += ["-t", self.names]
        return args

    def _pytest(self, report, again, only):
        args = ["-p", "buildmax_order", f"--junitxml={report}", "--tb=short"]
        packages = ""
        for folder in {self.folder, self.root}:
            for name in scans.LOCK_FILES:
                path = os.path.join(folder, name)
                if os.path.exists(path):
                    with open(path, encoding="utf-8", errors="replace") as file:
                        packages += file.read()
        if (self.since or again) and "pytest-cov" in packages:
            args.append("--no-cov")
        if "pytest-xdist" in packages and (again or not self.since):
            args += ["-n", "0" if again else "auto"]
        return args

    def _plugin(self, again, only):
        ends = self.files and [os.path.join(self.root, file) for file in self.files]
        if again:  # The name tests.test_a.TestB can only come from the file tests/test_a.py.
            names = [name.split(".") for name, _ in again]
            ends = {
                f"/{'/'.join(steps[:end])}.py"
                for steps in names
                for end in range(1, len(steps) + 1)
            }
        return PLUGIN.format(
            None if ends is None else tuple(ends), list(only), not again, self.names
        )


def run_command(command, folder, env, temp):
    """Run a command, and stop it with all that it started when it takes too long."""
    with open(os.path.join(temp, "output"), "w+", encoding="utf-8", errors="replace") as output:
        # The commands that cook records are shell text.
        process = subprocess.Popen(  # noqa: S602
            command,
            shell=True,
            cwd=folder,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            code = process.wait(TIMEOUT)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            with suppress(ProcessLookupError, PermissionError):  # When nothing is left of it.
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        output.seek(0)
        return code, output.read()


def read_report(report):
    """Read the report that both runners write in the same format."""
    try:
        cases = ElementTree.parse(report).iter("testcase")  # noqa: S314 - the runner wrote it.
    except (OSError, ElementTree.ParseError):
        return {}
    results = {}
    for case in cases:
        if case.find("skipped") is None:
            name = case.get("name")
            # pytest gives only the name of a file that it cannot load.
            test = (case.get("classname"), name) if case.get("classname") else (name, "loading")
            problem = case.find("failure")
            problem = case.find("error") if problem is None else problem
            reason = None
            if problem is not None:
                reason = problem.text or problem.get("message") or "It gives no reason."
            results[test] = results.get(test) or reason
    return results


def short(text):
    lines = [line.rstrip()[:300] for line in text.strip().split("\n") if line.strip()]
    if len(lines) > 15:
        lines = [*lines[:5], "...", *lines[-10:]]
    return "\n".join(lines)


def _pattern(text):
    """Return a pattern for exactly this text, which JavaScript reads too."""
    return re.sub(r"([\\^$.*+?()\[\]{}|/])", r"\\\1", text)


def _missing_files(commit, roots):
    """Name the .env files that the main folder has, and this folder of a ticket has not."""
    main = os.path.dirname(commit.common_dir)
    missing = []
    for root in sorted({".", *roots}):
        folder = os.path.join(main, root)
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
            file = os.path.normpath(os.path.join(root, name))
            here = os.path.exists(os.path.join(commit.root, file))
            if name.startswith(".env") and os.path.isfile(os.path.join(main, file)) and not here:
                missing.append(file)
    if missing:
        yield (
            f"\nNot in this folder, because git ignores it: {', '.join(missing)}. A test that needs "
            "a value from it fails here. Let the test set a made-up value itself."
        )


def _base(root):
    """Return the commit where the work of the ticket in this folder began."""
    commit = checks.Commit(root)
    if not commit.ticket:
        raise state.StateError(
            "This is not the folder of a ticket. Say `all`, or name the commit where the change "
            "begins."
        )
    return state.load(commit.common_dir)[commit.feature]["tickets"][commit.ticket]["base"]


def main(scope=""):
    """Return the exit code: 1 when a test failed, or when the tests could not run."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR"):
        os.environ.pop(name, None)  # A git hook sets these, and they can name another folder.
    top = scans.git(os.getcwd(), "rev-parse", "--show-toplevel").stdout.decode().rstrip("\n")
    try:
        since = None if scope == "all" else scope or _base(top)
        passed, shown = run_tests(top, since)
    except (state.StateError, scans.NotRunError) as reason:
        passed, shown = False, reason
    print(shown)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
