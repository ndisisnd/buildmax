"""The two hosts where a preview can open online, each behind the same action. The host's own tool
does the work, in a throwaway copy of the project (see show.py)."""

import json
import os
import re
import shutil
import subprocess

from buildmax import scans

LOGIN = re.compile(r"(vercel|wrangler) login|credentials|oken .*not valid|API_TOKEN|oauth/device")
TIMEOUT = 300  # Seconds, for each command.


class HostError(Exception):
    """The preview cannot go online. The message is meant for the user."""


class Vercel:
    name = "Vercel"
    marks = (".vercel/project.json",)  # `vercel link` leaves this.
    who = (
        "Vercel asks visitors to log in, unless Deployment Protection is off for this project. "
        "Then anyone with the link can open it."
    )

    def preview(self, copy, link):
        """Build and upload the copy of the app, and return its address."""
        path = os.path.join(copy.folder, self.marks[0])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        shutil.copy(link, path)
        # Where it sees an agent, the tool would open a login page and wait for it.
        env = {
            name: value
            for name, value in copy.env.items()
            if not name.startswith(("CLAUDE", "AI_AGENT"))
        }

        def vercel(*args):
            return _run(
                ["vercel", *args], copy.folder, env, "npm install -g vercel", "vercel login"
            )

        vercel("pull", "--yes", "--environment=preview")
        if not json.loads(vercel("list", "--json", "--yes", "--limit=1"))["deployments"]:
            raise HostError(
                "This project was never online, and Vercel makes the first upload the live version, "
                "also when it is meant as a preview."
            )
        settings, path = {}, os.path.join(copy.folder, "vercel.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as file:
                settings = json.load(file)
        with open(path, "w", encoding="utf-8") as file:
            json.dump({**settings, "installCommand": ""}, file)  # The packages are there.
        vercel("build", "--yes", "--target=preview")
        copy.add_guide()
        answer = json.loads(vercel("deploy", "--prebuilt", "--target=preview", "--yes", "--json"))
        return answer.get("deployment", answer)["url"]


class Cloudflare:
    name = "Cloudflare"
    marks = ("wrangler.jsonc", "wrangler.json", "wrangler.toml")
    who = "Anyone with the link can open it, unless Cloudflare Access protects it."

    def preview(self, copy, link):
        """Build and upload the copy of the app, and return its address."""
        with open(link, encoding="utf-8") as file:
            if not re.search(r"\bpreviews\b", file.read()):
                raise HostError(
                    'It needs a `previews` part in the settings. Add `"previews": {}` to '
                    f"{os.path.basename(link)} and commit it."
                )
        copy.build()
        output = os.path.join(copy.base, "wrangler.ndjson")
        # Unlike `wrangler versions upload`, this shares no data or settings with the live version.
        _run(
            ["wrangler", "preview", "--name", copy.name],
            copy.folder,
            {**copy.env, "WRANGLER_OUTPUT_FILE_PATH": output},
            "npm install -D wrangler@latest",
            "npx wrangler login",
        )
        with open(output, encoding="utf-8") as file:
            rows = [json.loads(line) for line in file if line.strip()]
        return next(row["deployment_urls"][0] for row in rows if row["type"] == "preview")


def connected(folders):
    """Yield each host that the project is connected to, with the file that shows it.

    Vercel comes first when both are there: its file is there only after someone linked the project,
    while settings for Cloudflare can come with a template.
    """
    for host in (Vercel(), Cloudflare()):
        paths = [os.path.join(folder, mark) for folder in folders for mark in host.marks]
        found = next(filter(os.path.exists, paths), None)
        if found:
            yield host, found


def _run(command, folder, env, install, login):
    """Return what the tool printed. An error can hold a secret, so its text is not shown."""
    shown = " ".join(command)
    try:
        done = scans.call(command, folder, env, stderr=subprocess.PIPE, timeout=TIMEOUT)
    except FileNotFoundError:
        raise HostError(f"`{command[0]}` is not installed. Run `{install}`.") from None
    except subprocess.TimeoutExpired:
        raise HostError(f"`{shown}` took more than {TIMEOUT // 60} minutes.") from None
    if done.returncode:
        if LOGIN.search(done.stdout + done.stderr):
            raise HostError(f"You are not logged in there. Run `{login}`.")
        raise HostError(f"`{shown}` failed. Run it in the project to see why.")
    return done.stdout
