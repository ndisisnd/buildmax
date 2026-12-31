"""The two scanners, Gitleaks for secrets and OSV-Scanner for packages, each behind one function."""

import json
import os
import subprocess
import tempfile

SECRETS = [
    *("gitleaks", "git", "--pre-commit", "--staged", "--redact", "--no-banner"),
    *("--report-format", "json", "--report-path", "-"),
]
LOCK_FILES = (
    *("package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock"),
    *("uv.lock", "poetry.lock", "requirements.txt", "go.mod", "Cargo.lock"),
    *("gradle.lockfile", "pubspec.lock", "Package.resolved"),
)
# For git: all files but those that nobody edits by hand, and the hidden ones.
EDITED = (":!.*", ":!*/.*", ":!*.snap", ":!*.min.*", *(f":!*{name}" for name in LOCK_FILES))
TIMEOUT = 60  # Seconds. OSV-Scanner itself gives up after about 15 without internet.


class NotRunError(Exception):
    """A check could not run. The message is meant for the user."""


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=False, capture_output=True)


def call(command, folder, env=None, **more):
    """Run a program that can ask nothing, and return its result. `stdout` has all that it said."""
    said = {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "text": True, **more}
    return subprocess.run(
        command, cwd=folder, env=env, stdin=subprocess.DEVNULL, check=False, **said
    )


def staged_secrets(root):
    """Return the rule, file, line and fingerprint of each secret in the staged changes."""
    try:
        result = subprocess.run(SECRETS, cwd=root, check=False, capture_output=True)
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
        (secret["RuleID"], secret["File"], secret["StartLine"], secret["Fingerprint"])
        for secret in found
    ]


def new_package_problems(root, files, before="HEAD"):
    """Compare the staged lock `files` with those of the commit `before`.

    Return two lists of text about the problems that are new: the serious ones, and the others.
    """
    with tempfile.TemporaryDirectory() as folder:
        args = []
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
    serious, others = {}, {}
    for side, package, group, vulnerabilities in packages:
        keys = {(package["ecosystem"], package["name"], id) for id in group["ids"]}
        if side == "after" and not keys & known:
            severity = _severity(group, vulnerabilities)
            text = (
                f"{package['name']} {package['version']}: {severity}, "
                f"https://osv.dev/{group['ids'][0]}"
            )
            (others if severity in ("Medium", "Low") else serious)[text] = True
    return list(serious), list(others)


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
