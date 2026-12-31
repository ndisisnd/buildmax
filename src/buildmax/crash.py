"""Runs the scripts of buildmax, and tells of a fault in buildmax itself in one plain sentence.

Without this, the agent sees a traceback and starts to read and repair buildmax.
"""

import os
import sys
from contextlib import suppress

from buildmax import log, spec, state
from buildmax.scans import NotRunError


def run(main, *args, failed=0):
    """Run `main` as a script. `failed` is the exit code when it cannot go ahead."""
    try:
        sys.exit(main(*args))
    except (state.StateError, NotRunError) as reason:
        print(reason)
    except Exception as error:  # noqa: BLE001 - whatever went wrong.
        print(told(error, os.getcwd(), args))
    sys.exit(failed)


def told(error, folder, args=()):
    """Log the fault, and return what to say about it."""
    at = error.__traceback__
    while at.tb_next:
        at = at.tb_next
    place = f"{os.path.basename(at.tb_frame.f_code.co_filename)}, line {at.tb_lineno}"
    what = f"{type(error).__name__}: {' '.join(str(error).split())[:300]} ({place})"
    with suppress(Exception):  # The log or the state can be what is broken.
        common_dir, branch = spec.place(folder)
        open_ = state.load(common_dir)
        feature = next((arg for arg in args if arg in open_), None)
        script = os.path.basename(sys.argv[0])
        feature = feature or state.owner(common_dir, branch)[0]
        log.add(common_dir, feature, "crash", "failed", f"{script}: {what}")
    return (
        f"buildmax itself has a fault here, not your project: {what}. Tell the user this. "
        "Running the same command again is safe. Then stop."
    )
