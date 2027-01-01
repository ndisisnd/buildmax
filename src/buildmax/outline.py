"""The files that a helper starts from, each with its functions and classes and their lines.

It matches text, which needs no package and finds most names. The pattern for TypeScript and
JavaScript comes from a benchmark in which it made helpers faster. Only its part for methods is
changed, for code without semicolons. So measure again after a change.
"""

import os
import re

from buildmax import scans

NAMES = {
    r"\.[mc]?[jt]sx?$": re.compile(
        r"^(?:export\s+)?(?:default\s+)?(?:declare\s+)?(?:abstract\s+)?(?:async\s+)?"
        r"(?:(?:function\*?|class|interface|type|enum)\s+([\w$]+)|(?:const|let|var)\s+([\w$]+)[^=\n]*=)"
        r"|^app\.\w+\(\s*['\"]([^'\"]+)"
        r"|^  (?:static |private |async |public )*(?:if|for|while|switch|catch|return|([\w$]+))"
        r"\((?:[^;\n]|\n(?:    |  \)|$))*\{\s*$"
        r"|^    case '([^']+)'",
        re.MULTILINE,
    ),
    r"\.py$": re.compile(r"^[ \t]*(?:async[ \t]+)?(?:def|class)[ \t]+(\w+)\s*[(:\[]", re.MULTILINE),
}
MOST = 120  # Names of one file.


def start_here(folder, paths, worktrees=()):
    """Return the section of the brief about these files, empty when none is in the project.

    The ticket can have a folder of its own. So a full path in another of the project's `worktrees`
    means the same file in `folder`.
    """
    folder, lines = os.path.realpath(folder), []
    for path in paths:
        full = os.path.realpath(os.path.join(folder, path))
        if os.path.isabs(path):
            tops = [top for top in map(os.path.realpath, worktrees) if _inside(full, top)]
            if tops:
                name = os.path.relpath(full, max(tops, key=len))
                full = os.path.realpath(os.path.join(folder, name))
        if _inside(full, folder) and os.path.isfile(full):
            lines.append(f"- {os.path.relpath(full, folder)}")
            names = ", ".join(f"{name}:{line}" for line, name in outline(full)[:MOST])
            lines += [f"  {names}"] if names else []
    return "\n".join(["Start here, not a limit:", *lines]) if lines else ""


def outline(file):
    """Return the line and name of what the file defines, or nothing for another language."""
    pattern = next((NAMES[end] for end in NAMES if re.search(end, file)), None)
    if not pattern:
        return []
    try:
        text = scans.read("", file)
    except OSError:  # It is not readable.
        return []
    return [
        (text.count("\n", 0, found.start()) + 1, found[found.lastindex])
        for found in pattern.finditer(text)
        if found.lastindex  # An `if(` at the place of a method has no name.
    ]


def _inside(path, folder):
    return path.startswith(folder + os.sep)
