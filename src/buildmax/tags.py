"""The tagged release of a tool: its next version number, the tag, and the release at GitHub.

The number in the project's files counts while it is higher than the last tag. Else the middle number
of the last tag goes up by one, because each feature is something new.
"""

import os
import re
import tempfile

from buildmax import hosts, scans
from buildmax.branches import ask_git, commit_all, head_of
from buildmax.state import StateError, change

TAG = re.compile(r"(v?)(\d+)\.(\d+)\.(\d+)")
JSON = re.compile(r'(^\s*"version":\s*")(\d+\.\d+\.\d+)(?=")', re.MULTILINE)
FILES = {
    "pyproject.toml": re.compile(
        r'(^\[project\]\n(?:(?!\[).*\n)*?version\s*=\s*")(\d+\.\d+\.\d+)(?=")', re.MULTILINE
    ),
    "package.json": JSON,
    os.path.join(".claude-plugin", "plugin.json"): JSON,
}
LOCKS = ("uv.lock", "package-lock.json")  # They repeat the number, right below the name.


def _numbers(tag):
    return tuple(map(int, TAG.fullmatch(tag).groups()[1:]))


def known(folder):
    """Return the version tags, the highest one last."""
    tags = ask_git(folder, "tag", "--list").stdout.split()
    return sorted(filter(TAG.fullmatch, tags), key=_numbers)


def next_tag(tags, written):
    """Return the next tag. `written` is the number in the project's files, if any."""
    numbered = sorted(filter(TAG.fullmatch, tags), key=_numbers)
    last = numbered[-1] if numbered else "v0.0.0"
    own = _numbers(written) if written else (0, 0, 0)
    if own <= _numbers(last):
        own = (_numbers(last)[0], _numbers(last)[1] + 1, 0)
    return TAG.fullmatch(last)[1] + ".".join(map(str, own))


def _written(folder, root):
    """Return the version by the path of each file that has one."""
    paths = [os.path.normpath(os.path.join(root, name)) for name in FILES]
    found = {path: FILES[name].search(scans.read(folder, path)) for path, name in zip(paths, FILES)}
    return {path: match[2] for path, match in found.items() if match}


def following(folder, root):
    """Return the tag of the release that comes next."""
    written = _written(folder, root).values()
    return next_tag(known(folder), max(written, key=_numbers, default=None))


def write(here, root):
    """Commit the next number to the files that have one, before the checks see them."""
    number = following(here.folder, root).lstrip("v")
    old = {path: text for path, text in _written(here.folder, root).items() if text != number}
    if not old:
        return
    changed = []
    for path, before in old.items():
        text = scans.read(here.folder, path)
        pattern = next(FILES[name] for name in FILES if path.endswith(name))
        name = re.search(r"""^\s*"?name"?\s*[=:]\s*["']([^"']+)""", text, re.MULTILINE)
        _write(here.folder, path, pattern.sub(rf"\g<1>{number}", text, count=1))
        changed.append(path)
        for lock in LOCKS if name else ():
            place = os.path.normpath(os.path.join(root, lock))
            text = scans.read(here.folder, place)
            same = rf'(name"?\s*[=:]\s*"{re.escape(name[1])}",?\n\s*"?version"?\s*[=:]\s*"){re.escape(before)}"'
            new = re.sub(same, rf'\g<1>{number}"', text)
            if new != text:
                _write(here.folder, place, new)
                changed.append(place)
    ask_git(here.folder, "add", "--", *changed)
    try:
        commit_all(here.folder, "-m", f"🔧 chore(release): set the version to {number}")
    except StateError:
        ask_git(here.folder, "checkout", "-q", "HEAD", "--", *changed)
        raise
    with change(here.common_dir, here.feature) as current:
        current.setdefault("numbered", []).append(head_of(here.folder))
        here.current["numbered"] = current["numbered"]


def _write(folder, path, text):
    with open(os.path.join(folder, path), "w", encoding="utf-8") as file:
        file.write(text)


def make(folder, tag, commit, text):
    """Tag this commit. Safe to run again."""
    there = head_of(folder, f"refs/tags/{tag}^{{commit}}")
    if there and there != commit:
        raise StateError(f"There is another release {tag} already, and buildmax never moves a tag.")
    if not there:
        made = ask_git(folder, "tag", "-a", tag, "-m", text.split("\n")[0], commit)
        if made.returncode:
            raise StateError(f"The tag {tag} was not made. Git says: {made.stderr.strip()}")


def publish(folder, tag, text):
    """Make the release at GitHub, unless it is there. Return its address."""

    def github(*args):
        command = ["gh", "release", *args]
        return hosts.run(command, folder, None, "brew install gh", "gh auth login").strip()

    try:
        return github("view", tag, "--json", "url", "--jq", ".url")
    except hosts.HostError:
        with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8") as file:
            file.write(text.partition("\n")[2].strip())
            file.flush()
            title = f"{tag}: {text.partition(chr(10))[0]}"
            words = ("--title", title, "--notes-file", file.name)
            return github("create", tag, "--verify-tag", *words)
