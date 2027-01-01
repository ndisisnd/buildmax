"""Opens and closes a preview: a throwaway copy of the reviewed commit, with the testing guide in it.

Nothing of the guide can stay behind in the project, a commit or the live app, because the copy is
outside the project and goes when the preview closes.
"""

import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import webbrowser
from contextlib import suppress
from pathlib import Path

from buildmax import branches, build, checks, hosts, run_tests, scans, state
from buildmax.state import StateError, change

GUIDE = "buildmax-guide.js"
TEMP = "buildmax-preview-"
START = 20  # Seconds in which the app must answer.


class BrokenError(StateError):
    """The feature cannot be built or installed, so it goes back to the build."""


class Copy:
    """The copy, with the packages and .env files of the project."""

    def __init__(self, project, commit, part, guide=None):
        self.env = checks.environment(part, project)  # First, because it can refuse.
        self.name, self.part, self.guide = (guide or {}).get("feature"), part, guide
        self.base = os.path.realpath(tempfile.mkdtemp(prefix=TEMP))
        self.top = top = os.path.join(self.base, "app")
        self.folder = os.path.normpath(os.path.join(top, part["root"]))
        self.path, self.built = "/", False  # The path in the address under which the app lives.
        os.mkdir(top)
        packed = scans.git(project, "archive", "--format=tar", commit).stdout
        subprocess.run(["tar", "-x", "-C", top], input=packed, check=True)
        for root in {".", *(each["root"] for each in checks.parts_of(project))}:
            here, there = os.path.join(project, root), os.path.join(top, root)
            for name in os.listdir(here):
                target = os.path.join(there, name)
                if re.match(r"node_modules$|\.env", name) and not os.path.lexists(target):
                    os.symlink(os.path.join(here, name), target)
        self.old_pages = set(self._pages())

    def _pages(self):
        for folder, folders, files in os.walk(self.folder):
            folders[:] = [name for name in folders if name != "node_modules"]
            yield from (os.path.join(folder, name) for name in files if name.endswith(".html"))

    def run(self, *command, **env):
        done = scans.call(command, self.folder, {**self.env, **env})
        if done.returncode:
            says = run_tests.short(done.stdout)
            raise BrokenError(f"The command `{shlex.join(command)}` fails. It says: {says}")

    def build(self):
        if self.built:
            return
        if self.guide or "build" in self.package().get("scripts", {}):
            self.run(self.part.get("packageManager") or "npm", "run", "build")
        if self.guide:
            self.add_guide()

    def package(self):
        return json.loads(scans.read(self.folder, "package.json") or "{}")

    def add_guide(self):
        """Put the guide in each page that the build made.

        It is a file of its own, because an app's security rules can forbid code inside a page.
        """
        pages = set(self._pages()) - self.old_pages
        if not pages:
            raise BrokenError("The build of the app made no page.")
        for page in pages:
            text, place, path = scans.read("", page), os.path.dirname(page), "/"
            _write(os.path.join(place, GUIDE), _script(self.guide))
            if GUIDE in text:
                continue  # `vercel build` makes two links to one file.
            # The page names its code as /base/assets/index.js, and assets/index.js is beside it.
            for address in re.findall(r"""<script[^>]*\ssrc=["']([^"']+)""", text):
                steps = address.split("/")
                for start in range(len(steps)):
                    if steps[start] and os.path.isfile(os.path.join(place, *steps[start:])):
                        path = "/".join([*steps[:start], ""])
                        break
            tag = f'<script defer src="{path}{GUIDE}"></script>'
            at = re.search(r"</head>|\Z", text, re.IGNORECASE).start()
            _write(page, text[:at] + tag + text[at:])
            if path[:1] == "/" and os.path.basename(page) == "index.html":
                self.path = path
        self.built = True


def show(common_dir, feature, folder, preview):
    """Open the preview in the place of the one before. Return its address, and what to say of it."""
    old = state.load(common_dir)[feature].get("preview", {})
    close(common_dir, feature)
    guide = {
        "feature": feature,
        "version": preview["commit"][:12],
        "steps": [
            {
                "do": step["do"],
                "see": step["see"],
                "before": step["mark"] == "passed",
                "said": step.get("comment", ""),
            }
            for step in preview["steps"]
        ],
        "tested": preview["tested"],
    }
    parts = checks.parts_of(folder) or [{"root": ".", "stack": None}]
    app = next((part for part in parts if _is_app(folder, part)), None)
    copy = Copy(folder, preview["commit"], app or parts[0], guide)
    preview = {**preview, "url": "", "folder": copy.base, "process": None}
    with change(common_dir, feature) as current:
        current["preview"] = preview
    said = []

    def start():
        url = _online(common_dir, folder, copy, said) if app else _install(copy, said)
        if not url:
            copy.build()
            port = re.search(r"localhost:(\d+)", old.get("url", ""))
            # What the user filled in belongs to the address, so it stays when a server died.
            same = port and old["commit"] == preview["commit"] and int(port[1])
            url = _serve(common_dir, feature, copy, same)
            said.append("It runs on this computer, and nobody else can open it.")
        with change(common_dir, feature) as current:
            current["preview"].update(url=url, folder=copy.base if os.path.isdir(copy.base) else "")
        return url

    url = branches.logged(common_dir, feature, None, "open preview", start)
    webbrowser.open(url)
    return url, " ".join(said)


def _online(common_dir, folder, copy, said):
    """Return the address at the host that the project is connected to, or None without one."""
    found = hosts.connected(common_dir, folder, copy.part["root"])
    if not found:
        return None
    host, link = found[0]
    if found[1:]:
        said.append(f"The project is connected to both hosts, and {host.name} was chosen.")
    try:
        url = host.preview(copy, link).rstrip("/") + copy.path
    except (hosts.HostError, OSError, ValueError, LookupError, StopIteration) as reason:
        why = reason if isinstance(reason, hosts.HostError) else "Its answer was not understood."
        said.append(f"It could not go online at {host.name}. {why}")
        return None
    shutil.rmtree(copy.base)
    said.append(f"It is online at {host.name}, apart from the live version. {host.who}")
    return url


def _serve(common_dir, feature, copy, port):
    """Start the app as it was built, reachable from this computer only. Return its address."""
    output = os.path.join(copy.base, "output")
    for _ in range(3):
        if not port:
            with socket.socket() as free:
                free.bind(("localhost", 0))
                port = free.getsockname()[1]
        command = ["vite", "preview", "--host", "localhost", "--port", str(port), "--strictPort"]
        with open(output, "w", encoding="utf-8") as file:
            process = subprocess.Popen(
                command,
                cwd=copy.folder,
                env={**copy.env, "NO_COLOR": "1"},
                stdin=subprocess.DEVNULL,
                stdout=file,
                stderr=subprocess.STDOUT,
                start_new_session=True,  # It goes on when Claude Code ends.
            )
        with change(common_dir, feature) as current:
            current["preview"]["process"] = [process.pid, _started(process.pid)]
        end = time.monotonic() + START
        while process.poll() is None and time.monotonic() < end:
            found = re.search(r"Local:\s+(http\S+)", scans.read("", output))
            if found:
                return found[1]
            time.sleep(0.03)
        _stop([process.pid, _started(process.pid)])
        port = None  # Another program can have it.
    raise StateError(f"The app did not start: {run_tests.short(scans.read('', output))}")


def install(copy):
    """Install a tool in the bin folder of its copy. Return whether it has a command to run."""
    if re.search(r"^\[project\.scripts\]", scans.read(copy.folder, "pyproject.toml"), re.MULTILINE):
        places = {"UV_TOOL_DIR": "tools", "UV_TOOL_BIN_DIR": "bin"}
        places = {name: os.path.join(copy.base, place) for name, place in places.items()}
        copy.run("uv", "tool", "install", copy.folder, **places)
    elif copy.package().get("bin"):
        copy.run("npm", "run", "build", "--if-present")
        copy.run("npm", "pack", "--pack-destination", copy.base)
        packed = next(name for name in os.listdir(copy.base) if name.endswith(".tgz"))
        copy.run("npm", "install", "-g", "--prefix", copy.base, os.path.join(copy.base, packed))
    else:
        return False
    return True


def _install(copy, said):
    """Install a tool, and open the guide as a page of its own."""
    commands = [f"cd {shlex.quote(os.path.join(copy.base, 'try'))}"]
    package, ready = copy.package(), install(copy)
    if ready:
        commands.append(f'export PATH={shlex.quote(os.path.join(copy.base, "bin"))}:"$PATH"')
        said.append("The tool is installed in a throwaway folder on this computer.")
    if os.path.exists(os.path.join(copy.folder, ".claude-plugin", "plugin.json")):
        commands.append(f"claude --plugin-dir {shlex.quote(copy.folder)}")
        said.append("A small sample project is ready to try it in.")
    elif not ready:
        script = next(
            (name for name in ("dev", "start") if name in package.get("scripts", {})), None
        )
        commands = [f"cd {shlex.quote(copy.folder)}", *([f"npm run {script}"] if script else [])]
        said.append("Only apps made with Vite can show the guide inside the app.")
    said.append("The guide opened as a page of its own, and starts with the commands to type.")
    for name in ("try", "guide"):
        os.mkdir(os.path.join(copy.base, name))
    subprocess.run(["git", "init", "-q", os.path.join(copy.base, "try")], check=True)
    _write(os.path.join(copy.base, "try", "README.md"), "# A sample project\n")
    page = Path(copy.base, "guide", "index.html")
    head = '<meta charset="utf-8"><meta name="viewport" content="width=device-width">'
    _write(
        page,
        f'<!doctype html><html lang="en"><head>{head}<title>Testing guide</title>'
        f'<script defer src="{GUIDE}"></script></head><body></body></html>',
    )
    _write(page.with_name(GUIDE), _script({**copy.guide, "commands": commands}))
    return page.as_uri()


def is_open(preview):
    """Return whether the user can open this preview. After a restart, one on this computer is gone."""
    process, folder = preview["process"], preview["folder"]
    here = is_running(process) if process else os.path.isdir(folder)
    return bool(preview["url"]) and (here or not folder)


def close(common_dir, feature):
    """Stop the preview, and remove its copy. What is online stays there."""
    with change(common_dir, feature) as current:
        preview = current.get("preview", {})
        _stop(preview.get("process"))
        if os.path.basename(preview.get("folder", "")).startswith(TEMP):
            shutil.rmtree(preview["folder"], ignore_errors=True)


def is_running(process):
    """Return whether this is still our own process, and not a later one with the same number."""
    return bool(process) and process[1] == _started(process[0]) != ""


def _started(pid):
    env = {**os.environ, "LC_ALL": "C", "TZ": "UTC"}
    said = scans.call(["ps", "-o", "stat=,lstart=", "-p", str(pid)], None, env).stdout
    status, _, started = said.strip().partition(" ")
    return "" if status.startswith("Z") else started.strip()  # Z has ended already.


def _stop(process):
    if is_running(process):
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(process[0], signal.SIGKILL)


def _is_app(folder, part):
    text = scans.read(os.path.join(folder, part["root"]), "package.json")
    return "vite" in scans.packages("package.json", text)


def _script(guide):
    # Text such as </script> does no harm, because this is not inside a page.
    source = scans.read(build.HERE, "guide.js")
    return source.replace("GUIDE_DATA", json.dumps(guide))


def _write(path, text):
    with open(path, "w", encoding="utf-8") as file:
        file.write(text)
