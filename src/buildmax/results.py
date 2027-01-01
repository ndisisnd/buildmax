"""Saved results: a check that passed does not run again on the same input.

Each clean pass is one small file, named by the fingerprint of everything that could affect it.
"""

import hashlib
import json
import os
import time

from buildmax import log


def run_check(  # noqa: PLR0913 - everything that can affect a result is an input.
    common_dir,
    feature,
    name,
    check,
    *,
    worktree,
    files,
    settings,
    tool_version,
    ticket=None,
    max_age=None,
    reusable=True,
):
    """Reuse the saved pass of this check, or run it. Return the row that was logged.

    `check()` returns an outcome and a detail for the log, and a dict of more for it. Only the outcome "passed" is saved.
    `files` names every file in `worktree` that can affect the result, also one that is missing.
    `settings` is the command or anything else that JSON can hold, without the worktree's own path.
    A result that is `max_age` seconds old or more is not reused.
    """

    def fingerprint():
        return _fingerprint(name, worktree, files, settings, tool_version) if reusable else None

    def record(outcome, detail="", **more):
        seconds = round(time.monotonic() - clock, 3)
        return log.add(common_dir, feature, name, outcome, detail, ticket, seconds, **more)

    started, clock = time.time(), time.monotonic()
    before = fingerprint()
    path = os.path.join(common_dir, "buildmax", "results", f"{before}.json")
    saved_seconds = _load(path, max_age) if before else None
    if saved_seconds is not None:
        return record("reused", saved_seconds=saved_seconds)

    clock = time.monotonic()
    try:
        outcome, detail, *more = check()
    except BaseException as error:
        record("failed", f"{type(error).__name__}: {error}")
        raise
    row = record(outcome, detail, **(more[0] if more else {}))
    if outcome == "passed" and before and fingerprint() == before:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as file:
            json.dump({"time": started, "seconds": row["seconds"]}, file)
    return row


def _load(path, max_age):
    """Return how many seconds the saved run took, or None when it cannot be reused."""
    try:
        with open(path, encoding="utf-8") as file:
            saved = json.load(file)
        age = time.time() - saved["time"]
        return saved["seconds"] if max_age is None or 0 <= age < max_age else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _fingerprint(name, worktree, files, settings, tool_version):
    """Return a hash of all inputs, or None when one of them cannot be read."""
    contents = {}
    for file in files:
        path = os.path.join(worktree, file)
        try:
            with open(path, "rb") as opened:
                content = hashlib.sha256(opened.read()).hexdigest()
        except (FileNotFoundError, NotADirectoryError):
            content = "missing"
        except OSError:
            return None
        contents[os.path.relpath(path, worktree)] = content
    inputs = json.dumps([name, settings, tool_version, contents], sort_keys=True)
    return hashlib.sha256(inputs.encode()).hexdigest()
