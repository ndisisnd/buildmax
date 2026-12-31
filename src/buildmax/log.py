"""The log of each feature branch: one file per feature, with one JSON row for each action.

Rows are only ever added. A row that was cut off, because its process was killed, is skipped.
"""

import fcntl
import hashlib
import json
import os
import re
from datetime import datetime, timezone


def add(  # noqa: PLR0913, PLR0917 - one input for each part of a row.
    common_dir, feature, action, outcome, detail="", ticket=None, seconds=None, **more
):
    """Log what was done (`action`), what happened (`detail`), the outcome and how long it took."""
    row = {
        "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "feature": feature,
        "ticket": ticket,
        "action": action,
        "outcome": outcome,
        "detail": detail,
        "seconds": seconds,
        **more,
    }
    line = json.dumps(row).encode() + b"\n"
    path = _path(common_dir, feature)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "ab+") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        if file.seek(0, os.SEEK_END):
            file.seek(-1, os.SEEK_END)
            if file.read(1) != b"\n":  # The last row was cut off: start on a new line.
                line = b"\n" + line
        file.write(line)
    return row


def rows(common_dir, feature):
    """Return the logged rows of a feature, oldest first."""
    try:
        with open(_path(common_dir, feature), "rb") as file:
            lines = file.readlines()
    except FileNotFoundError:
        return []
    found = []
    for line in lines:
        try:
            found.append(json.loads(line))
        except ValueError:  # noqa: PERF203 - one bad row must not hide the others.
            continue
    return found


def _path(common_dir, feature):
    # The hash keeps apart the branches that look the same as a file name.
    readable = re.sub(r"[^A-Za-z0-9]+", "-", feature)[:50]
    name = f"{readable}-{hashlib.sha256(feature.encode()).hexdigest()[:16]}.jsonl"
    return os.path.join(common_dir, "buildmax", "log", name)
