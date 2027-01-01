"""The two hosts where an app can be online, each behind the same actions: preview, deploy, look (what
is live now) and restore. The host's own tool does the work, on a throwaway copy of the project.

What `look` returns: "live", the version that people see; "latest", the newest one; "address"; and
"by_git", whether the host itself deploys when the main branch changes.
"""

import json
import os
import re
import shutil
import subprocess

from buildmax import scans

LOGIN = re.compile(
    r"(vercel|wrangler|gh auth) login|credentials|oken .*not valid|API_TOKEN|oauth/device"
)
# A workflow of the project that deploys by itself.
WORKFLOW = re.compile(r"vercel\b[^\n]*--prod|wrangler(@\S+)? deploy|wrangler-action")
ADDRESS = re.compile(r"https?://\S+|[\w-]+(\.[\w-]+)+[^\s*]*")
TIMEOUT = 300  # Seconds, for each command.


class HostError(Exception):
    """The host cannot do it. The message is meant for the user, and `said` is not, see `run`."""

    said = ""


class Vercel:
    name = "Vercel"
    marks = (".vercel/project.json",)  # `vercel link` leaves this.
    who = (
        "Vercel asks visitors to log in, unless Deployment Protection is off for this project. "
        "Then anyone with the link can open it."
    )

    def preview(self, copy, link):
        """Build and upload the copy of the app, and return its address."""
        link_here = os.path.join(copy.folder, self.marks[0])
        os.makedirs(os.path.dirname(link_here), exist_ok=True)
        shutil.copy(link, link_here)

        def vercel(*args):
            return self._run(copy.folder, *args)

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
        try:
            vercel("build", "--yes", "--target=preview")
        except HostError as reason:
            if "discontinued Node.js" not in reason.said:
                raise
            # An older tool does not know the newest Node.js. Without the setting, it takes its own.
            with open(link_here, encoding="utf-8") as file:
                known = json.load(file)
            del known["settings"]["nodeVersion"]
            with open(link_here, "w", encoding="utf-8") as file:
                json.dump(known, file)
            vercel("build", "--yes", "--target=preview")
        copy.add_guide()
        answer = json.loads(vercel("deploy", "--prebuilt", "--target=preview", "--yes", "--json"))
        return answer.get("deployment", answer)["url"]

    def _run(self, folder, *args):
        # Where it sees an agent, the tool would open a login page and wait for it.
        env = {
            name: value
            for name, value in _environment(folder).items()
            if not name.startswith(("CLAUDE", "AI_AGENT"))
        }
        return run(["vercel", *args], folder, env, "npm install -g vercel", "vercel login")

    def look(self, link, main):
        folder = os.path.dirname(os.path.dirname(link))
        with open(link, encoding="utf-8") as file:
            ids = json.load(file)
        team = f"?teamId={ids['orgId']}" if ids["orgId"].startswith("team_") else ""
        path = f"/v9/projects/{ids['projectId']}"
        project = json.loads(self._run(folder, "api", path + team))
        production = (project.get("targets") or {}).get("production")
        names = (production or {}).get("alias")
        if production and not names:  # So it is for what was uploaded after a rollback.
            found = json.loads(self._run(folder, "api", f"{path}/domains{team}"))["domains"]
            # A domain can also lead to another one, or belong to a branch.
            elsewhere = ("redirect", "gitBranch", "customEnvironmentId")
            names = [each["name"] for each in found if not any(map(each.get, elsewhere))]
        newest = json.loads(
            self._run(folder, "list", "--environment=production", "--limit=1", "--json", "--yes")
        )["deployments"]
        return {
            # After a rollback this is not the newest one, so ask who answers at the address.
            "live": names and json.loads(self._run(folder, "inspect", names[0], "--json"))["id"],
            "latest": newest[0]["id"] if newest else None,
            "address": f"https://{names[0]}" if names else None,
            "by_git": (project.get("link") or {}).get("productionBranch") == main,
        }

    def deploy(self, copy, link):
        """Upload the copy, which Vercel builds, as it does for Git."""
        inside = os.path.dirname(os.path.dirname(link)).endswith(f"/{copy.part['root']}")
        folder = copy.folder if inside else copy.top
        os.makedirs(os.path.join(folder, ".vercel"), exist_ok=True)
        shutil.copy(link, os.path.join(folder, self.marks[0]))
        for place, _, names in os.walk(copy.top):
            for path in (os.path.join(place, name) for name in names if name.startswith(".env")):
                if os.path.islink(path):  # The tool would upload the link to the user's file.
                    os.remove(path)
        self._run(folder, "deploy", "--prod", "--yes", "--json")

    def finish(self, link, version):
        """Wait until the version is built. After a rollback it goes live only when it is promoted."""
        folder = os.path.dirname(os.path.dirname(link))
        self._run(folder, "inspect", version, "--wait", "--timeout", "4m", "--json")
        if self.look(link, "")["live"] != version:
            self._run(folder, "promote", version, "--yes", "--timeout", "4m")

    def restore(self, link, version):
        folder = os.path.dirname(os.path.dirname(link))
        try:
            self._run(folder, "rollback", version, "--yes", "--timeout", "4m")
        except HostError as reason:
            if "(402)" not in reason.said:
                raise
            # The free plan rolls back one version only, but promotes any version that was live.
            self._run(folder, "promote", version, "--yes", "--timeout", "4m")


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
        # Unlike `wrangler versions upload`, this shares no data or settings with the live version.
        return self._upload(copy, "preview", "--name", copy.name)["deployment_urls"][0]

    def _run(self, folder, *args, **env):
        env = {**_environment(folder), **env}
        tool = ("npm install -D wrangler@latest", "npx wrangler login")
        return run(["wrangler", *args], folder, env, *tool)

    def _upload(self, copy, action, *args):
        copy.build()
        output = os.path.join(copy.base, "wrangler.ndjson")
        self._run(copy.folder, action, *args, WRANGLER_OUTPUT_FILE_PATH=output)
        with open(output, encoding="utf-8") as file:
            rows = [json.loads(line) for line in file if line.strip()]
        return next(row for row in rows if row["type"] == action)

    def look(self, link, main):
        folder = os.path.dirname(link)
        try:
            found = json.loads(self._run(folder, "deployments", "status", "--json"))
            live = max(found["versions"], key=lambda each: each["percentage"])["version_id"]
        except HostError as reason:
            if not re.search(r"10007|has no deployments", reason.said):
                raise
            live = None  # It was never online.
        by_git = self.by_git(folder, main)
        return {"live": live, "latest": live, "address": None, "by_git": by_git}

    def by_git(self, folder, main):
        """Return whether Cloudflare built the main branch. Only its mark at GitHub shows that."""
        commit = scans.git(folder, "rev-parse", f"refs/remotes/origin/{main}").stdout.decode()
        place = f"repos/{{owner}}/{{repo}}/commits/{commit.strip()}/check-runs"
        ask = ["gh", "api", place, "--jq", ".check_runs[].app.slug"]
        try:
            return "cloudflare-workers" in (run(ask, folder, None, "", "") if commit else "")
        except HostError:
            return False  # Then the worst is that the same app goes live twice.

    def deploy(self, copy, link):
        """Build and upload the copy, and return its address, or nothing when it has none."""
        # The list also holds timers and queues, and routes such as `shop.com/* (zone name: shop.com)`.
        targets = self._upload(copy, "deploy")["targets"]
        found = next(filter(None, map(ADDRESS.match, targets)), [""])[0]
        return found if not found or found.startswith("http") else f"https://{found}"

    def finish(self, link, version):
        """Do nothing, because each new version is live at once, also after a rollback."""

    def restore(self, link, version):
        words = "buildmax restored the version before"
        self._run(os.path.dirname(link), "rollback", version, "--message", words, "--yes")


def _environment(folder):
    """Return the environment in which the tools of this part of the project are found."""
    bins = [os.path.join(top, "node_modules", ".bin") for top in (folder, os.path.dirname(folder))]
    return {**os.environ, "PATH": os.pathsep.join([*bins, os.environ["PATH"]])}


def by_workflow(folder):
    """Return whether a workflow of the project deploys when the main branch changes."""
    place = os.path.join(folder, ".github", "workflows")
    names = os.listdir(place) if os.path.isdir(place) else ()
    return any(WORKFLOW.search(scans.read(place, name)) for name in names)


def connected(common_dir, folder, root):
    """Return each host that a part of the project is connected to, with the file that shows it.

    Git ignores the link to Vercel, so only the main folder has it.

    Vercel comes first when both are there: its file is there only after someone linked the project,
    while settings for Cloudflare can come with a template.
    """
    tops = (folder, os.path.dirname(common_dir))
    folders = [os.path.normpath(os.path.join(top, place)) for place in (root, ".") for top in tops]
    found = []
    for host in (Vercel(), Cloudflare()):
        paths = [os.path.join(folder, mark) for folder in folders for mark in host.marks]
        found += [(host, path) for path in paths if os.path.exists(path)][:1]
    return found


def run(command, folder, env, install, login):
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
        error = HostError(f"`{shown}` failed. Run it in the project to see why.")
        error.said = done.stdout + done.stderr
        raise error
    return done.stdout
