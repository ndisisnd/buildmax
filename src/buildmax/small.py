"""The short route for a small change or a bug: no spec, no tickets, no review, no acceptance tests.

The /buildmax:small skill runs this file. What the user asked for becomes one to three criteria that
count as approved, and the steps of the testing guide. The rest is a build as any other. A change
that meets a rule of a large ticket goes on by the full route.
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax import (
    branches,
    build,
    crash,
    journeys,
    log,
    migrations,
    preview,
    run_tests,
    scans,
    setup_repo,
    spec,
    state,
)
from buildmax.branches import ask_git
from buildmax.helper import carries
from buildmax.state import StateError

STORED = re.compile(
    r"(^|/)migrations?/|\.prisma$|(^|/)schema\.sql$|(^|/)(db|database|drizzle|supabase)/(.*/)?schema"
)
DELETES = re.compile(r"\b(DELETE\s+FROM|TRUNCATE|(DROP|ALTER)\s+TABLE)\b|\.deleteMany\(")
API = re.compile(
    r"(^|/)(api|routers?|controllers?|endpoints?)/|(^|/)routes?(/.*)?\.([mc]?[jt]s|py)$"
)
CONTRACT = re.compile(r"(^|/)(openapi|swagger)[^/]*$|\.(proto|graphql|gql)$")
ROUTE = re.compile(
    r"""\.(get|post|put|patch|delete|route)\(\s*["'`]/|\bexport .*\b(GET|POST|PUT|PATCH|DELETE)\b"""
)
# Looks, documents and settings.
NO_LOGIC = re.compile(
    r"\.(css|s[ac]ss|less|html?|md|mdx|txt|json[c5]?|ya?ml|toml|lock|svg|png|jpe?g|webp|gif|ico|woff2?)$"
    r"|\.config\.|(^|/)\.[^/]+$"
)
# What a person sees in code: how an element looks, text in quotes, and the text of an element.
WORDS = re.compile(
    r"""\s(?:class(?:Name)?|style|title|alt|placeholder|label|aria-[a-z]+)=(?:"[^"]*"|\{\{[^{}]*\}\})"""
    r"""|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`"""
    r"""|(?:(?<=[\w"'}/])|(?<=\n)[ \t]*)>[^<>{}=;]*(?=</?\w|\{)|\}[^<>{}=;]*(?=</)"""
)
# Elements that do nothing, and what a formatter adds when a text gets longer.
LAYOUT = re.compile(r"</?[a-z][a-z0-9]*/?>|\((?=<[A-Za-z])|(?<=>)\)|,(?=[)\]}])")


def open_change(folder, name, text):
    """Open the change on a branch of its own, and return what the main thread does next."""
    common_dir, branch = spec.place(folder)
    features = state.load(common_dir)
    spec.check_name(features, name)
    prefix = re.sub(r"^[^A-Z]+|[^A-Z0-9]", "", name.upper()) or "FIX"
    parts, guide = _read_request(text, f"{prefix}-1")

    feature = state.owner(common_dir, branch)[0]
    main, places = branches.main_branches(folder, features.get(feature, {"main": branch}))
    base = places[-1] if places else "HEAD"
    if setup_repo.START not in ask_git(folder, "show", f"{base}:CLAUDE.md").stdout:
        raise StateError(
            "This project is not set up for buildmax, or that is not committed. So make this change "
            "as usual, without buildmax."
        )
    # It never waits for an open feature or somebody's half-done work.
    apart = branch != main or ask_git(folder, "status", "--porcelain").stdout
    if apart:
        folder = _own_folder(common_dir, folder, name, base)
    more = {"small": guide, "approved": parts, "review": {"rounds": 0, "findings": {}}}
    spec.open_feature(folder, name, main=main, **more)
    log.add(common_dir, name, "small change", "passed", text)
    for place, _, command in branches.installs(folder) if apart else ():
        branches.logged(
            common_dir, name, None, "install packages", branches.install, place, command
        )
    build.start_build(common_dir, name, None)
    return f"{build.next_steps(common_dir, name)}\nWhen it has ended, {build.go_on(name)}"


def _read_request(text, story):
    """Return the request as criteria by ID, and as the text of the testing guide."""
    parts, guide, problems = {}, [], []
    for number, block in enumerate(build.read_blocks(text, ()), 1):
        level, words = block.get("test", ""), block.get("change", "").replace("|", r"\|")
        cells = [f"{story}.{number}", "Trivial" if level == "none" else "Major", words, level]
        problems += spec.wrong_criterion(cells, story, parts)
        parts[cells[0]] = " | ".join(cells[1:])
        guide.append(f"do: {block.get('do', '')}\nsee: {block.get('see', '')}\ncovers: {cells[0]}")
    if problems:
        raise StateError("\n- ".join(["The request has problems. Repair them:", *problems]))
    guide = "\n\n".join(guide)
    preview.read_guide(guide, parts, parts)
    return parts, guide


def _own_folder(common_dir, folder, name, base):
    """Make a folder beside the project, with a branch that starts from the main branch."""
    path = branches.own_folder(common_dir, name)  # A branch `name` can be in use elsewhere.
    made = ask_git(folder, "worktree", "add", "-q", "-b", f"feat/{name}", path, base)
    if made.returncode:
        raise StateError(f"The folder {path} could not be made. Git says: {made.stderr.strip()}")
    top = os.path.dirname(common_dir)
    names = [each for each in os.listdir(top) if each.startswith(".env")]
    for each in ask_git(top, "check-ignore", *names).stdout.split():  # The app needs them.
        os.symlink(os.path.join(top, each), os.path.join(path, each))
    return path


# What the change itself shows


def skeleton(text):
    """Return the code without what a person only reads or looks at, to compare two versions.

    It reads text and not syntax. So it does not see logic that hides in words, such as a name with
    a capital that the code compares, and it takes a new component for logic.
    """

    def seen(found):
        words = found[0].strip()
        if words[0] in ">}":
            return words[0]
        # Text with a value in it, or without a space or capital, can decide something.
        decides = "{" in words or not re.match(r".[A-Z#]|.*\s", words)
        return found[0] if words[0] in "\"'`" and decides else ""

    return LAYOUT.sub("", re.sub(r"\s+", "", WORDS.sub(seen, text)))


def with_logic(folder, since, files):
    """Return the files in which more changed than wording, looks or settings."""
    return [
        file
        for file in files
        if not (NO_LOGIC.search(file) or scans.TEST_FILE.search(file))
        and skeleton(ask_git(folder, "show", f"{since}:{file}").stdout)
        != skeleton(scans.read(folder, file))
    ]


def need_test(work):
    """Refuse a change of logic that was called wording. From then on, it needs a failing test."""
    if work.findings or any(not text.endswith(" | none") for text in work.criteria.values()):
        return
    base = work.ticket["base"]
    files = with_logic(work.folder, base, run_tests.changed_files(work.folder, base))
    if not files:
        return
    with state.change(work.common_dir, work.feature) as current:
        for name, text in work.criteria.items():
            words = text.split(" | ", 1)[1].rpartition(" | ")[0]
            current["approved"][name] = f"Major | {words} | unit"
    raise StateError(
        f"This changes how the app works, and not only its words or looks: {', '.join(files)}. So it "
        f"needs a test that fails without the change, with {', '.join(work.criteria)} in its name. Take the change out, "
        f"write the test, run `{build.HELPER} red {work.id} {work.feature}`, put the change back, and "
        "run `finish` again."
    )


def leave(common_dir, feature, current):
    """Return how the change goes on by the full route, or None when it is small."""
    rule = too_large(spec.folder_of(common_dir, feature), feature, current)
    if not rule:
        return None
    log.add(common_dir, feature, "leave short route", "warning", rule)
    return (
        f"{feature} is no small change, so it cannot ship by the short route. {rule} Its work stays on "
        "its branch. Tell the user that in one sentence. Then use the skill `buildmax:spec` for "
        f"{feature} itself: `open {feature}` brings it to the full route, with what is built. "
        f"If you may not use it, the user types `/buildmax:spec open {feature}`."
    )


def too_large(folder, feature, current):
    """Return the rule of a large ticket that the real change meets, with its files, or None.

    It goes by names of files, lines that changed, and the specs in the project. It does not know what
    a failure would do to the users. A change of only wording or looks meets just the first rule.
    """
    base = branches.base_of(folder, feature, current)
    files = ask_git(folder, "diff", "--name-only", "--no-renames", base, "HEAD").stdout.splitlines()

    def lines(names):
        shown = ask_git(folder, "diff", "-U0", base, "HEAD", "--", *names).stdout if names else ""
        return "\n".join(line for line in shown.splitlines() if line[:1] in ("+", "-"))

    code = {file: lines([file]) for file in with_logic(folder, base, files)}
    tests = lines([file for file in files if scans.TEST_FILE.search(file)])
    stored = migrations.find(folder)[1]
    specs = journeys.specs_of(folder)
    critical = re.findall(r"^\|\s*(\S+)\s*\|\s*Critical", "\n".join(specs.values()), re.MULTILINE)
    # Each commit of a helper names the spec that it was for.
    names = [f"--grep={spec.SPECS}/{name}" for name in specs if journeys.is_critical(specs[name])]
    behind = names and ask_git(folder, "log", "-F", "--format=", "--name-only", *names, base).stdout
    found = {
        build.RULES["data"]: [
            *(file for file in files if file in stored or STORED.search(file)),
            *(file for file in code if DELETES.search(code[file])),
        ],
        build.RULES["api"]: [
            *(file for file in files if CONTRACT.search(file)),
            *(file for file in code if API.search(file) or ROUTE.search(code[file])),
        ],
        build.RULES["journey"]: [file for file in code if names and file in behind.split("\n")],
        "It changes the test of a Critical criterion.": [
            id for id in critical if carries(tests, id)
        ],
    }
    return next((f"{rule} See {', '.join(hits)}." for rule, hits in found.items() if hits), None)


def main(name):
    print(open_change(os.getcwd(), name, sys.stdin.read()))


if __name__ == "__main__":
    crash.run(main, *sys.argv[1:])
