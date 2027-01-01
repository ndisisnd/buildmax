"""Takes the results that the user pastes, as /buildmax:accept and the text that the guide copies.

This is a UserPromptSubmit hook, for two reasons. Claude Code does not see a long paste as a
command, but hands its text to this hook. And no shell ever sees the user's comments, because they
come in as JSON. A prompt from an agent has other text in front, so an agent cannot accept.
"""

import json
import os
import re
import sys

# Before the imports, because this runs at every prompt.
PROMPT = re.compile(
    r"\s*(?:<pasted_content[^>]*>\s*)?/buildmax:accept(?![\w-])(.*?)(?:</pasted_content[^>]*>\s*)?",
    re.DOTALL,
)
STEP = re.compile(
    r"^Step (\d+), (passed before|passed|failed|not checked)\b.*(?:\n[ \t]+Comment: (.*))?",
    re.MULTILINE | re.IGNORECASE,
)


def answer(prompt, folder):
    """Return what Claude reads beside the prompt, or None when the prompt is about something else."""
    found = PROMPT.fullmatch(prompt)
    if not found:
        return None
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from buildmax import crash, preview, spec, state  # noqa: PLC0415

    text = found[1].strip()
    head, _, body = text.partition("\n")
    marks = {
        int(number): (mark.lower(), (comment or "").strip())
        for number, mark, comment in STEP.findall(body)
    }
    everything = re.fullmatch(r"(.*?)\s*all passed\.?", text, re.IGNORECASE)
    try:
        common_dir, branch = spec.place(folder)
        name, _, commit = (everything[1] if everything else head).partition(" ")
        open_ = [
            each
            for each, saved in state.load(common_dir).items()
            if saved.get("preview", {"outcome": 1})["outcome"] is None
        ]
        name = name or (open_[0] if len(open_) == 1 else "")
        feature = state.find(common_dir, branch, name if marks or everything else "")
        if marks or everything:
            marks = None if everything else marks
            shown = preview.take_results(common_dir, feature, commit.strip(), marks)
        else:
            shown = (
                "Nothing was recorded, because these are no results. Tell the user to press `Copy "
                "results` in the guide of the preview and paste that here, or to type "
                "`/buildmax:accept all passed`."
            )
    except state.StateError as reason:
        shown = f"Nothing was recorded. Tell the user: {reason}"
    except Exception as error:  # noqa: BLE001 - whatever went wrong.
        shown = crash.told(error, folder)
    return f"buildmax: {shown}"


if __name__ == "__main__":
    call = json.load(sys.stdin)
    shown = answer(call["prompt"], call["cwd"])
    if shown:
        print(shown)
