"""Runs and logs one check before a commit. prek calls this file, as prek.toml says (see prek.py):

    checks.py CHECK PART [FILE ...]

It runs at the top of the project. PART is the folder of a part of the project, or ".".
"""

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import results, scans, state

# How each formatter checks files, and how it repairs them.
FORMATTERS = {
    "biome": (
        "biome format --no-errors-on-unmatched --files-ignore-unknown=true {file}",
        "npx biome format --write {file}",
    ),
    "prettier": ("prettier --check --ignore-unknown {file}", "npx prettier --write {file}"),
    "black": ("uv run black --check {file}", "uv run black {file}"),
    "ruff-format": (
        "uv run ruff format --check --force-exclude {file}",
        "uv run ruff format {file}",
    ),
    "rust": ("cargo fmt --check", "cargo fmt"),
}
# The program that runs the tools, and the file that lists the installed versions. Results of
# other package managers are not reused, because a new version of a tool would go unseen.
VERSIONS = {
    "uv": ("uv", ".venv/pyvenv.cfg"),  # uv itself installs what uv.lock says before each run.
    "npm": ("node",),  # See `versions`.
    "pnpm": ("node", "node_modules/.pnpm/lock.yaml"),
}
ONE_BY_ONE = re.compile(r"(dirname|<) \{file\}")
DAY = 24 * 3600


class Commit:
    """The commit that is being made: where it is, and the feature and ticket it belongs to."""

    def __init__(self, root):
        self.root = root
        self.common_dir = next(state.common_dirs(root))
        branch = _text(root, "symbolic-ref", "--short", "-q", "HEAD").strip() or "HEAD"
        self.feature, self.ticket = state.owner(self.common_dir, branch)
        self.branch = branch

    def run(self, name, check, **inputs):
        inputs = {"files": [], "settings": None, "tool_version": None, **inputs}
        return results.run_check(
            self.common_dir,
            self.feature,
            name,
            check,
            worktree=self.root,
            ticket=self.ticket,
            **inputs,
        )

    def content(self):
        """Return what stands for all files: a hash of the staged ones, and the names of others."""
        staged = hashlib.sha256(_text(self.root, "ls-files", "-s").encode()).hexdigest()
        others = _text(self.root, "ls-files", "-o", "-m", "-z", "--exclude-standard")
        return staged, others.split("\0")[:-1]


def part_checks(part, folder):
    """Return the command of each check that cook set up for this part of the project.

    A command with {file} in it takes the changed files. The others check the whole part.
    """
    commands = part["commands"]
    lint, one = commands.get("lint"), commands.get("lintFile")
    # The same tool can do with the changed files, if it takes several at once.
    same = one and lint and one.split()[0] == lint.split()[0] and not ONE_BY_ONE.search(one)
    if same or not lint:
        lint = one
    found = {
        "format": commands.get("format") or _formatter(part, folder, lint or "")[0],
        "lint": lint,
        "types": commands.get("typecheck"),
        "security": commands.get("floorFile") or commands.get("floor"),
    }
    return {check: command for check, command in found.items() if command}


def _formatter(part, folder, lint):
    """Return how the part's formatter checks and repairs files."""
    kept = part.get("pieces", {}).get("format", {}).get("option", "").split(":")[-1]
    name = kept or part["stack"]
    if part["stack"] == "web" and not kept:
        with open(os.path.join(folder, "package.json"), encoding="utf-8") as file:
            name = "prettier" if '"prettier"' in file.read() else None
        if os.path.exists(os.path.join(folder, "biome.json")):
            name = "biome"
    elif name == "python" and "ruff check" in lint and "ruff format" not in lint:
        name = "ruff-format"  # cook leaves this out where the project had settings of its own.
    return FORMATTERS.get(name, (None, None))


def tidy(root, files):
    """Let the project's formatter repair these files. What it cannot do, the commit checks name."""
    for part, folder, mine in _by_part(root, files):
        _quietly(_formatter(part, folder, part["commands"].get("lint") or "")[1], part, root, mine)


def judge(root, files):
    """Return what the lint and type checks say about these files, or nothing when all is well."""
    found = []
    for part, folder, mine in _by_part(root, files):
        commands = part_checks(part, folder)
        found.append(_quietly(commands.get("lint"), part, root, mine))
        types = _quietly(commands.get("types"), part, root, mine).splitlines()
        # The type check looks at the whole part, also where nothing changed.
        found += [line for line in types if any(file in line for file in mine)]
    return "\n".join(filter(None, found))


def _by_part(root, files):
    """Yield each part of the project with its folder, and the files that its tools know."""
    kinds = {"web": (".ts", ".tsx", ".js", ".jsx", ".json", ".css"), "python": (".py",)}
    for part in parts_of(root):
        folder = os.path.normpath(os.path.join(root, part["root"]))
        mine = [os.path.relpath(os.path.join(root, file), folder) for file in files]
        mine = [file for file in mine if file.endswith(kinds.get(part["stack"], ()))]
        mine = [file for file in mine if file[:3] != "../" and os.path.exists(f"{folder}/{file}")]
        if mine:
            yield part, folder, mine


def _quietly(command, part, root, files):
    """Run a tool on these files, and return what it says when it is not content."""
    if not command:
        return ""
    folder = os.path.join(root, part["root"])
    # The commands that cook records are shell text.
    result = scans.call(_fill(command, files), folder, environment(part, root), shell=True)  # noqa: S604
    return result.stdout.strip() if result.returncode else ""


def parts_of(root):
    """Return the parts of the project that have commands, as cook recorded them."""
    try:
        with open(os.path.join(root, ".cook", "stack.lock.json"), encoding="utf-8") as file:
            return [part for part in json.load(file)["parts"] if part.get("commands")]
    except FileNotFoundError:
        return []


def environment(part, root):
    """Return the environment in which the tools that are installed for this part are found."""
    folders = (os.path.join(root, part["root"]), root)
    bins = [os.path.join(folder, "node_modules", ".bin") for folder in folders]
    python = [os.path.join(folder, ".venv", "bin") for folder in folders]
    if part["stack"] == "web" and not any(map(os.path.isdir, bins)):
        where = "" if part["root"] == "." else f" in the folder {part['root']}"
        raise scans.NotRunError(
            f"The tools are not installed here. Run `{part.get('packageManager')} install`{where}."
        )
    return {**os.environ, "PATH": os.pathsep.join([*bins, *python, os.environ["PATH"]])}


def versions(part, root):
    """Return the files that list the installed versions, and the version of what runs the tools."""
    manager = part.get("packageManager")
    program, *names = VERSIONS.get(manager, (None,))
    folders = (os.path.join(root, part["root"]), root)
    version = version_of(program)
    if version and manager == "npm":
        # The list differs between `npm install` and `npm ci`, also when the packages are the same.
        for folder in folders:
            path = os.path.join(folder, "node_modules", ".package-lock.json")
            if os.path.exists(path):
                with open(path, encoding="utf-8") as file:
                    packages = json.load(file)["packages"].items()
                version.append(
                    {name: each.get("version") for name, each in packages if "optional" not in each}
                )
    return [os.path.join(folder, name) for folder in folders for name in names], version


def check_tool(commit, check, root, files):
    """Run a tool that cook set up for the part in the folder `root`."""
    with open(os.path.join(commit.root, ".cook", "stack.lock.json"), encoding="utf-8") as file:
        part = next(part for part in json.load(file)["parts"] if part["root"] == root)
    folder = os.path.normpath(os.path.join(commit.root, root))
    command = part_checks(part, folder)[check]
    files = [os.path.relpath(os.path.join(commit.root, file), folder) for file in files]
    where = "" if root == "." else f" in the folder {root}"

    def run():
        env = environment(part, commit.root)
        groups = [[file] for file in files] if ONE_BY_ONE.search(command) else [files]
        failed = False
        for group in groups:
            # The commands that cook records are shell text, and the file names in them are quoted.
            text = _fill(command, group)
            result = subprocess.run(text, shell=True, cwd=folder, env=env, check=False)  # noqa: S602
            failed = failed or result.returncode != 0
        return "failed" if failed else "passed", command

    staged, others = commit.content()
    installed, version = versions(part, commit.root)
    row = commit.run(
        check if root == "." else f"{check} {root}",
        run,
        files=others + installed,
        settings=[command, files, staged],
        tool_version=version,
        reusable=bool(version) and part["source"] == "cook",
    )
    if row["outcome"] == "failed":
        repair = _formatter(part, folder, part["commands"].get("lint") or "")[1]
        if check == "format" and repair:
            print(f"Run `{_fill(repair, files)}`{where}, stage the files, and commit again.")
        else:
            print("Repair what is listed above, stage the files, and commit again.")
    return row["outcome"] != "failed"


def check_secrets(commit):
    found = []

    def run():
        found.extend(scans.secrets(commit.root, *scans.STAGED))
        places = [f"{rule} in {file}, line {line}" for _, rule, file, line, _ in found]
        return "failed" if found else "passed", "; ".join(places)

    staged, others = commit.content()
    row = commit.run(
        "secrets",
        run,
        files=others,
        settings=[scans.SECRETS, staged, _text(commit.root, "rev-parse", "-q", "--verify", "HEAD")],
        tool_version=version_of("gitleaks"),
    )
    if found:
        print(
            f"There is a secret in this commit: {row['detail']}.\n"
            "Take it out of the file and keep it outside the project, such as in a .env file that "
            "git ignores. If anyone else could have seen it, replace it with a new one.\n"
            "Only after the user has confirmed that it is a false alarm, add this to .gitleaksignore:"
        )
        for *_, fingerprint in found:
            print(fingerprint)
    return not found


def package_problems(commit, files, before="HEAD"):
    """Log what is wrong with the packages in these lock files, and return it in three lists."""
    found = [[], [], []]

    def run():
        found[:] = scans.new_package_problems(commit.root, files, before)
        serious, *others = found
        outcome = "failed" if serious else "warning" if any(others) else "passed"
        return outcome, "; ".join([*serious, *others[0], *others[1]])

    commit.run(
        "packages",
        run,
        files=files,
        settings=[
            _text(commit.root, "ls-tree", before, "--", *files),
            scans.exceptions(commit.root),
        ],
        tool_version=version_of("osv-scanner"),
        max_age=DAY,
    )
    return found


def check_packages(commit, files):
    """Stop for a serious problem in a package that this commit adds."""
    serious = package_problems(commit, files)[0]
    if serious:
        print("This commit adds a package with a serious security problem:", *serious, sep="\n- ")
        print("Take a version without the problem, or another package, and commit again.")
        print(
            "Only when there is none, and the user has agreed: an exception in "
            f"{scans.EXCEPTIONS}, with its id, `reason` and `effectiveUntil` under [[IgnoredVulns]]."
        )
    return not serious


def check_changelog(commit):
    """Keep CHANGELOG.md for the one entry that comes when all is built. A merge can bring others."""
    tickets = state.load(commit.common_dir).get(commit.feature, {}).get("tickets", {}).values()
    open_ = commit.branch != commit.feature or any(each["status"] != "done" for each in tickets)
    merging = scans.git(commit.root, "rev-parse", "-q", "--verify", "MERGE_HEAD").stdout
    refused = bool(commit.ticket) and open_ and not merging
    commit.run("changelog", lambda: ("failed" if refused else "passed", ""), reusable=False)
    if refused:
        print(
            f"This is the branch of ticket {commit.ticket}, and it cannot change CHANGELOG.md. "
            "buildmax writes one entry for the whole feature later.\n"
            "Run `git restore --staged CHANGELOG.md`, and commit again."
        )
    return not refused


def main(check, root, *files):
    """Return the exit code: 0 lets the commit go on."""
    try:
        commit = Commit(os.getcwd())
        if check == "secrets":
            passed = check_secrets(commit)
        elif check == "packages":
            passed = check_packages(commit, files)
        elif check == "changelog":
            passed = check_changelog(commit)
        else:
            passed = check_tool(commit, check, root, files)
    except Exception as error:  # noqa: BLE001 - a check that did not run has not passed.
        print(f"This check could not run, so the commit was stopped. {error}")
        return 1
    return 0 if passed else 1


def _fill(command, files):
    return command.replace("{file}", " ".join(map(shlex.quote, files)))


def _text(root, *args):
    return scans.git(root, *args).stdout.decode(errors="surrogateescape")


def version_of(program):
    """Return what changes when the program is updated, without the time it takes to ask it."""
    path = shutil.which(program) if program else None
    if not path:
        return None
    file = os.stat(path)
    return [os.path.realpath(path), file.st_size, file.st_mtime_ns]


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
