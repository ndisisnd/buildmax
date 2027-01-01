"""The one changelog entry of a feature. A model writes the text, and this gives it its number."""

import os
import re
from datetime import date

from buildmax import build, log, progress, scans, setup_repo, spec
from buildmax.branches import ask_git, commit_all, head_of
from buildmax.state import StateError, change

ENTRY = """The last checks passed. Now write the changelog entry of the whole feature, which is also the text of its pull request, for a product owner and without attribution:

{command} <<'EOF'
<Headline: what people can do now, in at most 80 characters>

<One to three sentences: what a person can now do, and why. No file names or code terms.>

- `<path>`: <Added, Changed, Fixed or Removed, and what. A line for each file that matters>
EOF

This also runs the checks again and ships, which can take many minutes: run it in the background, without a timeout, end your turn, and read its output when it has ended.

The changed files: {files}
What the commits say:

{commits}"""


def ask(here):
    """Return what the main thread needs to write the entry."""
    span = f"{here.main}..HEAD"
    commits = ask_git(here.folder, "log", "--reverse", "--no-merges", "--format=%B", span).stdout
    command = f"{build.SCRIPT} entry {here.feature}"
    files = ", ".join(changed(here))[:3000]
    shown = progress.work(here.common_dir, here.feature, "entry")
    return build.under(shown, [ENTRY.format(command=command, files=files, commits=commits[:12000])])


def changed(here):
    places = ("--", ":!CHANGELOG.md", f":!{spec.SPECS}")
    return ask_git(
        here.folder, "diff", "--name-only", here.main, "HEAD", *places
    ).stdout.splitlines()


def parts(text):
    """Return the headline, the summary and the lines about files."""
    head, _, rest = text.strip().partition("\n")
    summary, mark, lines = f"\n{rest.strip()}".partition("\n- ")
    return head.strip(), summary.strip(), (mark + lines).strip()


def take(common_dir, feature, text):
    """Check the form of the entry, and keep it."""
    head, summary, lines = parts(text)
    problems = []
    if not 0 < len(head) <= 100 or head[0] in "#-<`":
        problems.append("The first line is the headline, in at most 80 characters.")
    if not summary or re.search(r"^(#|<|Spec:)", summary, re.MULTILINE):
        problems.append("Then come one to three sentences, between empty lines.")
    if not re.search(r"^- `[^`]+`: \w", lines, re.MULTILINE):
        problems.append("Then come lines such as: - `src/app.ts`: Added the button")
    if re.search(r"^#|Co-Authored-By|Generated (with|by)", text, re.MULTILINE | re.IGNORECASE):
        problems.append("Leave out titles, and who or what wrote it.")
    if problems:
        raise StateError("\n- ".join(["The entry has problems. Repair them:", *problems]))
    entry = {"text": text.strip(), "commit": head_of(spec.folder_of(common_dir, feature))}
    with change(common_dir, feature) as current:
        current["entry"] = entry


def with_entry(old, entry, today):
    """Return the changelog with this entry on top, under the next free number."""
    newline, old = "\r\n" if "\r\n" in old else "\n", old.replace("\r\n", "\n")
    number = 1 + max(map(int, re.findall(r"^### \[(\d+)\]", old, re.MULTILINE)), default=0)
    first = re.search(r"^## .*|\Z", old, re.MULTILINE)
    at = first.end() if first[0].strip() == f"## {today}" else first.start()
    day = [] if at == first.end() and first[0] else [f"## {today}"]
    blocks = [old[:at].strip("\n"), *day, f"### [{number}] — {entry}", old[at:].strip("\n")]
    return "\n\n".join(filter(None, blocks)).replace("\n", newline) + newline


def write(here, text):
    """Commit the entry on top of what the main branch has. Changes nothing when it is there."""
    old = scans.git(here.folder, "show", f"{here.main}:CHANGELOG.md").stdout.decode()
    head, summary, lines = parts(text)
    entry = "\n\n".join([head, summary, spec_line(here), lines])
    today = date.today().isoformat()  # noqa: DTZ011 - the user's own day.
    new = with_entry(old or setup_repo.CHANGELOG, entry, today)
    if scans.git(here.folder, "show", "HEAD:CHANGELOG.md").stdout.decode() == new:
        return
    path = os.path.join(here.folder, "CHANGELOG.md")
    with open(path, "w", encoding="utf-8", newline="") as file:
        file.write(new)
    ask_git(here.folder, "add", "CHANGELOG.md")
    technical = f"Technical:\n- CHANGELOG.md — add the entry of {here.feature}"
    words = ("📝 docs(changelog): describe the feature", summary, technical, spec_line(here))
    commit_all(here.folder, *(part for each in words for part in ("-m", each)))
    log.add(here.common_dir, here.feature, "changelog entry", "passed", head)


def undo_half(here):
    """Take back an entry that was written and not committed, because something interrupted it."""
    dirty = ask_git(here.folder, "status", "--porcelain").stdout
    head = parts(here.current.get("entry", {"text": "\0"})["text"])[0]
    if dirty[3:] == "CHANGELOG.md\n" and head in scans.read(here.folder, "CHANGELOG.md"):
        ask_git(here.folder, "reset", "-q", "--", "CHANGELOG.md")
        if ask_git(here.folder, "checkout", "-q", "--", "CHANGELOG.md").returncode:
            os.remove(os.path.join(here.folder, "CHANGELOG.md"))  # Main has none yet.


def spec_line(here):
    if "small" in here.current:
        return f"Spec: none, a small change ({', '.join(here.current['approved'])})"
    prefix = re.search(r"Prefix: ?(\S+)", here.current["approved"]["title"])[1]
    return f"Spec: {prefix} ({spec.SPECS}/{here.feature}.md)"
