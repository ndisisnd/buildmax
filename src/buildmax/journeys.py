"""The critical journeys: one short browser test for each spec that calls its journey critical.

Its tests have a name such as "CSV journey: download a month", with the prefix of the spec."""

import glob
import json
import os
import re
import shlex
import socket
import tempfile

from buildmax import checks, run_tests, scans, spec
from buildmax.scans import NotRunError

# For a project without its own, because cook adds Playwright without settings to most projects.
CONFIG = """export default {{
  testDir: {app}, testMatch: "**/*.e2e.*", outputDir: {output},
  use: {{ baseURL: "http://localhost:{port}", actionTimeout: 10000 }},
  webServer: {{ command: "npx vite --port {port} --strictPort", cwd: {app}, port: {port} }},
}};
"""
NO_BROWSER = re.compile(r"Executable doesn't exist|playwright install")


def specs_of(root):
    """Return the text of each spec in the project by its file name."""
    folder = os.path.join(root, spec.SPECS)
    names = sorted(os.listdir(folder)) if os.path.isdir(folder) else ()
    return {name: scans.read(folder, name) for name in names if name.endswith(".md")}


def is_critical(text):
    return re.search(r"^Journey:\s*critical", text, re.MULTILINE)


def check(commit, feature):
    """Run and log the journeys. Return what is wrong, and what to show, both empty when they pass."""
    prefixes = {
        name: re.search(r"^Prefix:\s*(\w+)", text, re.MULTILINE)[1]
        for name, text in specs_of(commit.root).items()
        if is_critical(text)
    }
    part = next((part for part in checks.parts_of(commit.root) if part["stack"] == "web"), None)
    if not prefixes:
        return "", "No spec calls its journey critical."
    if not part:
        return "", "Not walked in a browser, because this is not a web app."
    home = os.path.normpath(os.path.join(commit.root, part["root"]))
    if not glob.glob(os.path.join(home, "node_modules", ".bin", "playwright")):
        raise NotRunError(
            "The critical journey could not be tried, because this project has no Playwright. This "
            f"adds it: `{part.get('packageManager', 'npm')} add -D @playwright/test`"
        )
    own_settings = bool(glob.glob(os.path.join(home, "playwright.config.*")))
    tracked = sorted(run_tests.tracked(commit.root))
    tests = {name: scans.read(commit.root, name) for name in tracked if "e2e/" in name}
    files = {
        prefix: [name for name, text in tests.items() if re.search(rf"\b{prefix} journey\b", text)]
        for prefix in prefixes.values()
    }
    own = prefixes.get(f"{feature}.md")
    if own and not files[own]:
        place = f"e2e/{feature}.spec.ts"
        if not own_settings:  # Vitest takes a .spec file for its own, and tsc often knows only src.
            place = f"{'src/' if os.path.isdir(f'{home}/src') else ''}e2e/{feature}.e2e.ts"
        place = os.path.normpath(os.path.join(part["root"], place))
        return "No browser test walks the critical journey of this feature.", (
            f"Write one short Playwright test of its main path in {place}, as a user walks it, with a "
            f'name that starts with "{own} journey:".'
        )
    names = sorted({name for each in files.values() for name in each})
    return _run(commit, part, home, names, own_settings)


def _run(commit, part, folder, files, own_settings):
    names = [os.path.relpath(os.path.join(commit.root, name), folder) for name in files]
    command = " ".join(["playwright test", *map(shlex.quote, names), "--reporter=junit"])
    wrong = []

    def run():
        with tempfile.TemporaryDirectory() as temp:
            report = os.path.join(temp, "report.xml")
            env = {**checks.environment(part, commit.root), "PLAYWRIGHT_JUNIT_OUTPUT_FILE": report}
            config = os.path.join(temp, "playwright.config.mjs")
            if not own_settings:
                with socket.socket() as free, open(config, "w", encoding="utf-8") as file:
                    free.bind(("localhost", 0))
                    places = {"output": f"{temp}/results", "app": folder}
                    places = {name: json.dumps(place) for name, place in places.items()}
                    file.write(CONFIG.format(port=free.getsockname()[1], **places))
            given = "" if own_settings else f" --config={config}"
            code, output = run_tests.run_command(command + given, folder, env, temp)
            found = run_tests.read_report(report)
        failed = {" > ".join(test): reason for test, reason in found.items() if reason}
        output = "\n".join(failed.values()) or output
        if NO_BROWSER.search(output):
            raise NotRunError(
                "The critical journey could not be tried, because Playwright's browser is missing "
                "on this computer. This adds it: "
                "`npx playwright install --only-shell chromium`"
            )
        if code or not found:
            names = ", ".join(failed) or "no test ran"
            wrong.extend((f"The critical journey fails: {names}.", run_tests.short(output)))
        return "failed" if wrong else "passed", ", ".join(failed)

    installed, version = checks.versions(part, commit.root)
    commit.run(
        "critical journeys",
        run,
        files=[*run_tests.tracked(commit.root), *installed],
        settings=command,
        tool_version=version,
        reusable=bool(version),
    )
    return tuple(wrong) or ("", f"walked in a real browser ({', '.join(files)})")
