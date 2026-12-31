"""Approves reading the bundled kermit skill, which lies outside the user's project.

Claude Code runs this PermissionRequest hook (see hooks/hooks.json) only when it is about to ask
for permission to read. Printing nothing, or failing, leaves that question to be asked.
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
KERMIT = os.path.join(ROOT, "skills", "kermit") + os.sep

call = json.load(sys.stdin)
path = os.path.join(call["cwd"], call["tool_input"]["file_path"])
# A ".." after a symlink means one file to the system and another if dropped as text first.
if all(os.path.realpath(p).startswith(KERMIT) for p in (path, os.path.normpath(path))):
    decision = {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}
    print(json.dumps({"hookSpecificOutput": decision}))
