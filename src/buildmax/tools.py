"""Puts a project's tools in place: the ones that cook recommends for its language, and the
programs that the commit checks and scans need."""

import json
import os
import shutil
import subprocess
import sys

PROGRAMS = ("prek", "gitleaks", "osv-scanner")
COOK = os.path.expanduser("~/.claude/skills/cook/scripts/cook_stack.py")
# buildmax runs the checks itself. cook's own hooks would run them again on every turn.
OFF = "hook.pre,hook.post,hook.stop"
# The files that cook brings are left as they are, because cook updates them.
BIOME = """{
  "vcs": { "enabled": true, "clientKind": "git", "useIgnoreFile": true },
  "files": { "includes": ["**", "!**/.claude", "!**/.cook", "!**/*.config.*"] },
  "formatter": { "indentStyle": "space" },
  "linter": { "enabled": false }
}
"""
SILENT = dict.fromkeys(("stdin", "stdout", "stderr"), subprocess.DEVNULL)


class NotDoneError(Exception):
    """A part of the setup could not be done. The message is meant for the user."""


def add_tools(root):
    """Add what is missing, and return what was done and what could not be done."""
    done, not_done = [], []
    missing = [name for name in PROGRAMS if not shutil.which(name)]
    # Homebrew and the project's packages do not touch each other, so they install together.
    brew = None
    if missing and shutil.which("brew"):
        brew = subprocess.Popen(["brew", "install", *missing], **SILENT)
    try:
        done += _recommended(root)
    except NotDoneError as reason:
        not_done.append(str(reason))
    if brew:
        brew.wait()
    for name in missing:
        if shutil.which(name):
            done.append(f"Installed {name}")
        else:
            not_done.append(
                f"{name} is missing and could not be installed. Run `brew install {name}` "
                "(Homebrew itself comes from https://brew.sh), then run setup again."
            )
    return done, not_done


def _recommended(root):
    """Have cook add the tools for the project's language, and Biome where no formatter is."""
    if not os.path.isfile(COOK):
        raise NotDoneError(
            "cook is not installed, so this project got no lint, format or test tools. "
            "Install the cook skill in ~/.claude/skills/cook, then run setup again."
        )
    answer = _cook(root, "setup", "--apply", "--off", OFF)
    if answer["status"] == "already":
        return []
    if answer["status"] != "applied":
        return _question(answer)
    rows = {part["root"]: part for part in answer["rows"]["parts"]}
    parts = answer.get("parts") or [{**answer, "root": "."}]
    parts = [{**part, **rows.get(part["root"], {})} for part in parts]
    bare = [part for part in parts if _needs_formatter(root, part)]
    problem = None if answer["installed"] else answer["installError"].split("\n")[0]
    for part in bare:
        add = [part["packageManager"], "add", "-D", "@biomejs/biome"]
        folder = os.path.join(root, part["root"])
        if not problem and subprocess.run(add, cwd=folder, check=False, **SILENT).returncode:
            problem = f"`{' '.join(add)}` failed"
    if problem:
        # cook would call the project set up from now on, and the next run would not try again.
        _cook(root, "remove", "--apply")
        raise NotDoneError(
            f"the project's tools could not be installed, so none were added ({problem}). "
            "Check the internet connection, then run setup again."
        )
    for part in bare:  # Only now, because cook leaves ESLint out when it sees this file.
        path = os.path.join(root, part["root"], "biome.json")
        with open(path, "w", encoding="utf-8") as file:
            file.write(BIOME)
    return [_summary(part, part in bare) for part in parts]


def _cook(root, *args):
    result = subprocess.run(
        [sys.executable, COOK, *args, "--json", "--project", root],
        stdin=subprocess.DEVNULL,
        check=False,
        capture_output=True,
        text=True,
    )
    try:
        return json.loads(result.stdout)
    except ValueError:
        error = result.stderr.strip().split("\n")[-1]
        raise NotDoneError(f"cook could not add the project's tools: {error}") from None


def _question(answer):
    """Say what cook needs from the user. cook changed nothing."""
    lines = answer.get("blockers") or answer["message"]
    if isinstance(lines, str):
        lines = [lines]
    # Indented lines are details, except where they name an option.
    text = " ".join(line.strip() for line in lines if line[0] != " " or "--" in line)
    if "which package manager" in text:
        raise NotDoneError(
            f"{lines[0]} Keep exactly one lock file: run `npm install` (or pnpm, yarn or bun) "
            "if there is none, or delete the ones you do not use. Then run setup again."
        )
    if "Run again with" not in text:
        raise NotDoneError(text)
    if "found no checks" in text or "found nothing to check" in text:
        return [
            "No tools chosen yet: cook found no code it knows. Run setup again once there is code"
        ]
    raise NotDoneError(
        f"{text} Tell Claude which one you want, and let it run "
        f"`python3 {COOK} setup --apply --off {OFF}` with that answer."
    )


def _needs_formatter(root, part):
    if part.get("stack") != "web" or any(row["piece"] == "format" for row in part["rows"]):
        return False
    with open(os.path.join(root, part["root"], "package.json"), encoding="utf-8") as file:
        return '"prettier"' not in file.read()  # cook sees Prettier only by its settings file.


def _summary(part, biome):
    if part.get("source") == "skip":
        return f"No tools for {part['root']}/: {part['reason']}"
    tools = [row for row in part["rows"] if row["piece"] in ("types", "lint", "format", "tests")]
    added = [row["recommendLabel"] for row in tools if row["choice"] == "ADD"]
    if biome:
        added.append("Biome (formatter only)")
    kept = [row["yours"] for row in tools if row["choice"] != "ADD" and row["yours"]]
    says = [f"added {', '.join(added)}"] if added else []
    if kept:
        says.append(f"kept your {', '.join(kept)}")
    kind = part["cookStack"] or part["kind"]
    name = kind if part["root"] == "." else f"{part['root']}/ ({kind})"
    return f"Tools for {name}: {'; '.join(says)}"
