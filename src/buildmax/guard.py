"""Keeps the main thread from building: during a build, only helpers edit code and tests."""

import os

from buildmax.state import common_dirs, load


def refusal(path, by_helper):
    """Return why this edit is refused, or None when it may go ahead."""
    path = os.path.realpath(path)
    if by_helper or path.lower().endswith(".md"):
        return None
    for common_dir in common_dirs(path):
        features = load(common_dir).items()
        building = [branch for branch, feature in features if feature["step"] == "build"]
        if building:
            return (
                f"buildmax: a build is open ({', '.join(building)}), so the main thread does not "
                f"edit code or tests. Hand this change to a helper agent: {path}"
            )
    return None
