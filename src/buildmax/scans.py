"""The two scanners, Gitleaks for secrets and OSV-Scanner for packages, each behind one function."""

import json
import os
import re
import subprocess
import tempfile
from datetime import date

SECRETS = [
    *("gitleaks", "git", "--redact", "--no-banner"),
    *("--report-format", "json", "--report-path", "-"),
]
STAGED = ("--pre-commit", "--staged")
EXCEPTIONS = "osv-scanner.toml"
LOCK_FILES = (
    *("package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock"),
    *("uv.lock", "poetry.lock", "requirements.txt", "go.mod", "Cargo.lock"),
    *("gradle.lockfile", "pubspec.lock", "Package.resolved"),
)
# For git: all files but those that nobody edits by hand, and the hidden ones.
EDITED = (":!.*", ":!*/.*", ":!*.snap", ":!*.min.*", *(f":!*{name}" for name in LOCK_FILES))
TEST_FILE = re.compile(
    r"(^|/)(tests?|__tests__|e2e)/|[._-](test|spec)s?\.|(^|/)(test_[^/]*|conftest\.py)$|Tests?\.\w+$"
)
# A package in pyproject.toml, where it is in quotes, or in requirements.txt.
REQUIREMENT = re.compile(
    r"""(?:["']|^)([A-Za-z0-9][\w.-]*)(?:\[[^\]]*\])?\s*(?:[<>~=!]=|[<>@]|$)""", re.MULTILINE
)
TIMEOUT = 60  # Seconds. OSV-Scanner itself gives up after about 15 without internet.


class NotRunError(Exception):
    """A check could not run. The message is meant for the user."""


def read(folder, file):
    """Return the text of a file, empty when it is not there."""
    try:
        with open(os.path.join(folder, file), encoding="utf-8", errors="replace") as opened:
            return opened.read()
    except FileNotFoundError:
        return ""


def recorded(root):
    """Return what cook recorded about the project."""
    return json.loads(read(root, os.path.join(".cook", "stack.lock.json")) or '{"parts": []}')


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=False, capture_output=True)


def call(command, folder, env=None, **more):
    """Run a program that can ask nothing, and return its result. `stdout` has all that it said."""
    said = {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "text": True, **more}
    return subprocess.run(
        command, cwd=folder, env=env, stdin=subprocess.DEVNULL, check=False, **said
    )


def secrets(root, *where):
    """Return the commit, rule, file, line and fingerprint of each secret there."""
    try:
        result = subprocess.run([*SECRETS, *where], cwd=root, check=False, capture_output=True)
        found = json.loads(result.stdout)
    except (OSError, ValueError):
        found, result = [], None
    if not result or (result.returncode and not found):
        # What Gitleaks said is left out, because it could hold the secret.
        raise NotRunError(
            "The search for secrets did not work. Check that `gitleaks version` runs, "
            "and that any .gitleaks.toml in the project is correct."
        )
    return [
        tuple(
            secret.get(key, "") for key in ("Commit", "RuleID", "File", "StartLine", "Fingerprint")
        )
        for secret in found
    ]


def new_package_problems(root, files, before="HEAD"):
    """Compare the staged lock `files` with those of the commit `before`.

    Return three lists of text: the serious problems that are new, the others that are new, and the
    serious ones that were there before.
    """
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, EXCEPTIONS)
        with open(path, "w", encoding="utf-8") as config:
            config.write(exceptions(root))
        args = [f"--config={path}"]
        for number, file in enumerate(files):
            for side, commit in (("before", before), ("after", "")):
                content = git(root, "show", f"{commit}:{file}")
                if content.returncode == 0:  # Otherwise the file is not there on this side.
                    path = os.path.join(folder, side, str(number), os.path.basename(file))
                    os.makedirs(os.path.dirname(path))
                    with open(path, "wb") as copy:
                        copy.write(content.stdout)
                    args += ["-L", path]
        packages = _scan(args)
    known = {
        (package["ecosystem"], package["name"], id)
        for side, package, group, _ in packages
        if side == "before"
        for id in group["ids"]
    }
    serious, others, old = {}, {}, {}
    for side, package, group, vulnerabilities in packages:
        keys = {(package["ecosystem"], package["name"], id) for id in group["ids"]}
        if side == "after":
            severity = _severity(group, vulnerabilities)
            text = (
                f"{package['name']} {package['version']}: {severity}, "
                f"https://osv.dev/{group['ids'][0]}"
            )
            small = severity in ("Medium", "Low")
            if not keys & known:
                (others if small else serious)[text] = True
            elif not small:
                old[text] = True
    return list(serious), list(others), list(old)


def exceptions(root):
    """Return the exceptions of the project that still hold, as settings for OSV-Scanner.

    The date is judged here, because the name of its key differs between versions of the scanner.
    """
    kept = []
    text = re.sub(r"^\s*#.*\n?", "", read(root, EXCEPTIONS), flags=re.MULTILINE)
    for block in filter(str.strip, re.split(r"^\s*(?=\[)", text, flags=re.MULTILINE)):
        id = re.search(r"""^\s*id\s*=\s*["']([\w-]+)["']""", block, re.MULTILINE)
        until = re.search(
            r"^\s*(?:effective|ignore)Until\s*=\s*(\d{4}-\d\d-\d\d)", block, re.MULTILINE
        )
        reason = re.search(r"""^\s*reason\s*=\s*["']\s*[^\s"']""", block, re.MULTILINE)
        if not (block.startswith("[[IgnoredVulns]]") and id and until and reason):
            raise NotRunError(
                f"Each exception in {EXCEPTIONS} needs an id, a reason and the last day on which it "
                'holds:\n[[IgnoredVulns]]\nid = "GHSA-..."\nreason = "..."\neffectiveUntil = 2027-03-31'
            )
        if date.fromisoformat(until[1]) >= date.today():  # noqa: DTZ011 - the user's own day.
            kept.append(f'[[IgnoredVulns]]\nid = "{id[1]}"\n')
    return "".join(kept)


def _scan(args):
    """Return (side, package, group of problems, all problems) for each group that is found."""
    try:
        result = subprocess.run(
            ["osv-scanner", "scan", "source", "--format", "json", *args],
            check=False,
            capture_output=True,
            timeout=TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired):
        result = None
    # 0 is no problems, 1 is problems, 128 is no packages. All others are errors.
    if not result or result.returncode not in (0, 1, 128):
        raise NotRunError(
            "The packages could not be checked for known security problems. "
            "Check the internet connection, and that `osv-scanner --version` runs."
        )
    if result.returncode == 128:
        return []
    return [
        (found["source"]["path"].split(os.sep)[-3], each["package"], group, each["vulnerabilities"])
        for found in json.loads(result.stdout)["results"]
        for each in found["packages"]
        for group in each["groups"]
    ]


def _severity(group, vulnerabilities):
    score = float(group["max_severity"] or 0)
    if score:
        levels = ((9, "Critical"), (7, "High"), (4, "Medium"), (0, "Low"))
        return next(name for least, name in levels if score >= least)
    words = {
        problem.get("database_specific", {}).get("severity")
        for problem in vulnerabilities
        if problem["id"] in group["ids"]
    }
    names = {"CRITICAL": "Critical", "HIGH": "High", "MODERATE": "Medium", "LOW": "Low"}
    return next((name for word, name in names.items() if word in words), "not rated")


def packages(name, text):
    """Return the packages that a file such as package.json asks for."""
    if name != "package.json":
        return set(REQUIREMENT.findall(text))
    lists = json.loads(text or "{}")
    return {
        package
        for kind in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
        for package in lists.get(kind, {})
    }
