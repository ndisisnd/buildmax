"""The connection to Claude Code: a PreToolUse hook for its edit tools (see hooks/hooks.json).

Claude Code runs this file directly, with whatever `python3` it finds. Exit code 2 refuses the
edit. Any other failure also stops it, because the hook is set to block when it fails.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from buildmax.guard import refusal


def main():
    try:
        call = json.load(sys.stdin)
        edit = call["tool_input"]
        path = os.path.join(call["cwd"], edit.get("file_path") or edit["notebook_path"])
        # Claude Code sends an agent_id only when a helper calls.
        reason = refusal(path, by_helper=bool(call.get("agent_id")))
    except Exception as error:  # noqa: BLE001 - whatever went wrong, stop the edit.
        reason = f"buildmax could not check this edit, so it was stopped. {error}"
    if reason:
        print(reason, file=sys.stderr)
        sys.exit(2)


main()
