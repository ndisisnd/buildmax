"""The smoke tests: does what was just shipped answer, and does it start? They always run."""

import os
import re
import shutil
import subprocess
import tempfile
import time
from urllib.parse import urljoin, urlsplit

from buildmax import branches, run_tests, scans, show
from buildmax.state import StateError

PAUSE = 3  # Seconds between the tries, because a new version is not everywhere at once.
TRIES = 3
FILE = re.compile(
    r"""<script\b[^>]*?\ssrc=["']([^"']+)|<link\b(?=[^>]*(?:stylesheet|modulepreload))
    [^>]*?\shref=["']([^"']+)""",
    re.VERBOSE | re.IGNORECASE,
)
# Only opens the page, as any visitor does, so that nothing can change real data.
BROWSER = """
(async () => {
  const browser = await require("@playwright/test").chromium.launch();
  const page = await browser.newPage(), errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto(process.argv[1]);
  const seen = () => document.body.innerText.trim() || document.querySelector("img, svg, canvas");
  const there = await page.waitForFunction(seen, null, { timeout: 5000 }).catch(() => null);
  console.log(there ? "SHOWN" : "EMPTY " + errors.join("; ").slice(0, 300));
  await browser.close();
})();
"""
CRASH = re.compile(r"Traceback|Cannot find (module|package)|SyntaxError|ModuleNotFoundError")


def app(address, folder):
    """Check that the page of the live app answers, loads its own files, and shows something."""
    for _ in range(TRIES):
        wrong = _look(address)
        if not wrong:
            break
        time.sleep(PAUSE)
    if wrong:
        raise StateError(wrong)
    env = {**os.environ, "NODE_PATH": os.path.join(folder, "node_modules")}
    done = scans.call(["node", "-e", BROWSER, address], folder, env)
    if "EMPTY" in done.stdout:
        why = done.stdout.split("EMPTY")[1].strip()
        raise StateError(f"{address} stays empty in a browser. {why}")
    shown = "The page answers and loads its files"
    if "SHOWN" in done.stdout:
        return f"{shown}, also in a real browser."
    return f"{shown}. No browser tried it, because this project has no Playwright with a browser."


def _look(address):
    wrong, page, at = _get(address)
    if wrong:
        return wrong
    if show.GUIDE in page:
        return "The testing guide is in the live app."
    for found in FILE.findall(page):
        file = urljoin(at, found[0] or found[1])
        if urlsplit(file).netloc == urlsplit(at).netloc:
            wrong, text, _ = _get(file)
            # A host can answer with the start page where a file is missing.
            if wrong or re.match(r"\s*<(!doctype )?html", text, re.IGNORECASE):
                return wrong or f"The file {file} is missing."
    return ""


def _get(address):
    """Return what is wrong, the text, and the address where it came from."""
    # curl, because the certificates of Python are not installed on each computer.
    shape = "\n%{http_code} %{url_effective}"
    done = scans.call(
        ["curl", "-sL", "--max-time", "20", "-w", shape, address], None, errors="replace"
    )
    text, _, last = done.stdout.rpartition("\n")
    code, _, at = last.partition(" ")
    if code in ("401", "403") or urlsplit(at).netloc == "vercel.com":
        raise scans.NotRunError(f"{address} asks visitors to log in, so it could not be tried.")
    if done.returncode or code != "200":
        what = f"answers with the error {code}" if code.strip("0") else "does not answer"
        return f"{address} {what}.", "", ""
    return "", text, at


def tool(source, tag, part):
    """Install the tagged release in a throwaway folder, and start it."""
    with tempfile.TemporaryDirectory() as temp:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        made = ["git", "clone", "-q", "--depth", "1", "--branch", tag, source, "release"]
        done = scans.call(made, temp, env)
        if done.returncode:
            says = run_tests.short(done.stdout)
            raise StateError(f"The release {tag} could not be downloaded: {says}")
        clone = os.path.join(temp, "release")
        for folder, lock, command in branches.installs(clone):
            if lock != "uv.lock":  # uv does that itself when it installs the tool.
                branches.install(folder, lock, command)
        copy = show.Copy(clone, "HEAD", part)
        try:
            show.install(copy)
            _start(copy)
        finally:
            shutil.rmtree(copy.base)


def _start(copy):
    """Start each command of the tool, and have Claude Code check a harness."""
    place = os.path.join(copy.base, "bin")
    commands = [
        [name, "--help"] for name in sorted(os.listdir(place) if os.path.isdir(place) else ())
    ]
    commands = [each for each in commands if os.access(os.path.join(place, each[0]), os.X_OK)]
    if os.path.exists(os.path.join(copy.top, ".claude-plugin", "plugin.json")) and shutil.which(
        "claude"
    ):
        commands.append(["claude", "plugin", "validate", copy.top])
    env = {**copy.env, "PATH": f"{place}{os.pathsep}{copy.env['PATH']}"}
    for command in commands:
        try:
            done = scans.call(command, copy.base, env, timeout=30)
        except subprocess.TimeoutExpired:  # It runs, and waits for something.
            continue
        # Another code can only mean that the tool does not know --help.
        if done.returncode in (126, 127) or CRASH.search(done.stdout):
            says = run_tests.short(done.stdout)
            raise StateError(f"`{' '.join(command)}` does not work: {says}")
