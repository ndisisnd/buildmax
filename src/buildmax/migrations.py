"""The migration check: tries the changes to how data is stored on an empty database of this computer.

It never touches the live database, and nothing in buildmax does. Known are plain SQL files, as D1,
Prisma, Drizzle and Supabase use them, for SQLite and Postgres. Others count as not tried.
"""

import json
import os
import re
import shutil
import sqlite3
import tempfile
import time

from buildmax import run_tests, scans, ship
from buildmax.branches import ask_git
from buildmax.state import StateError

FILE = re.compile(r"(?:^|/)(?:migrations?|drizzle)/.*\.(?:sql|[jt]s|py|rb)$")
UNDO = re.compile(r"(^|[./_-])down\.sql$")
# A folder with another name, in the settings of Cloudflare or Drizzle.
FOLDER = re.compile(r"""(?:migrations_dir"?\s*[:=]|\bout:)\s*["'](?:\./)?([^"']+?)/?["']""")
SETTINGS = re.compile(r"(^|/)(wrangler\.(jsonc?|toml)|drizzle\.config\.\w+)$")
# What removes data or changes its type. An unknown thing after DROP counts too.
KEEPS = (
    r"(?:INDEX|CONSTRAINT|VIEW|TRIGGER|POLICY|FUNCTION|RULE|DEFAULT|NOT|IDENTITY|EXPRESSION|ROLE)\b"
)
DELETES = re.compile(
    rf"\bDROP\s+(?!{KEEPS})[^;]*|\bTRUNCATE\b[^;]*|\bDELETE\s+FROM\b[^;]*|\bMODIFY\s+COLUMN\b[^;]*"
    r'|\bALTER\s+(?:COLUMN\s+)?(?:"[^"]+"|\w+)\s+(?:SET\s+DATA\s+)?TYPE\b[^;]*',
    re.IGNORECASE,
)
RUNS = re.compile(
    r"prisma migrate deploy|drizzle-kit migrate|d1 migrations apply|supabase (db push|migration up)"
)
# What a Supabase project has, and an empty Postgres has not.
SUPABASE = re.compile(r"\b(auth|storage|vault|extensions|anon|authenticated|service_role)\b")
BACKUP = 24 * 3600  # Seconds. An older copy misses too much.


def find(folder):
    """Return the settings about migrations by file, and the migrations of the project."""
    tracked = sorted(run_tests.tracked(folder))
    settings = {name: scans.read(folder, name) for name in tracked if SETTINGS.search(name)}
    places = [
        os.path.normpath(os.path.join(os.path.dirname(name), found)) + "/"
        for name, text in settings.items()
        for found in FOLDER.findall(text)
    ]

    def is_one(name):
        known = FILE.search(name) or (name.endswith(".sql") and name.startswith(tuple(places)))
        return known and not UNDO.search(name) and not scans.TEST_FILE.search(name)

    return settings, [name for name in tracked if is_one(name)]


def check(here, commit):
    """Return the problems, and what to show. Both are empty when the feature has no migration."""
    folder, (settings, files) = here.folder, find(here.folder)
    changed = ask_git(folder, "diff", "--name-only", here.main, "HEAD").stdout.splitlines()
    new = [name for name in files if name in changed]
    if not new:
        return [], ""
    kind = _kind(folder, new[0], files, settings)
    wrong, not_tried = [], []

    def run():
        try:
            failed = _try(folder, files, kind)
        except scans.NotRunError as reason:
            not_tried.append(str(reason))
            return "not run", str(reason)
        wrong.extend(filter(None, [failed]))
        return "failed" if failed else "passed", failed

    commit.run("migration check", run, files=files, settings=[here.main, kind])
    if wrong:
        text = f"The migration {wrong[0]}"
        return [ship.Problem("MIG", text, "Repair it. Never run it on a real database.")], ""
    says = [f"The migration could not be tried: {why}" for why in not_tried]
    return _questions(here, new, kind, settings, says)


def _questions(here, new, kind, settings, says):
    """Return what the user must do before this may reach the live database, and what to show."""
    names, how = ", ".join(new), ""
    hits = [(name, DELETES.search(scans.read(here.folder, name))) for name in new]
    lost = [
        f"{name} can delete data (`{' '.join(hit[0].split())[:80]};`)" for name, hit in hits if hit
    ]
    if says and not kind:
        lost = lost or [f"It is not known if {names} deletes data"]
    apply, backup = _commands(here, new[0], settings, kind)
    if not _is_automatic(here.folder):
        says.append(
            f"Nothing in this project shows that {names} runs on the live database by itself."
        )
        how = f"Run `{apply}`, before the new version of the app needs it. "
    if lost:
        says = [f"{'. '.join(lost)}, and restoring the app cannot bring that back.", *says]
        how = (
            f"First make a backup: `{backup}`. {how}Then `/buildmax:cancel {{id}} backup: <file>` is "
            "your yes, with the file of the backup"
        )
    elif how:
        how += "Then `/buildmax:cancel {id} it has run` goes on"
    elif not says:
        return [], f"The migration {names} passed on an empty database"
    how = how and f"{how}. buildmax never changes the live database itself."
    keys = {"backup": True} if lost else {}
    return [ship.Problem("MIG", " ".join(says), "", (), False, keys, how)], ""


def _kind(folder, file, files, settings):
    """Return the kind of database, or None when nothing says it."""
    tops = {file[: at.end()] for at in re.finditer("/", file)}
    marks = ("migration_lock.toml", "meta/_journal.json")
    text = "".join(scans.read(folder, top + mark) for top in tops for mark in marks)
    drizzle = "".join(text for name, text in settings.items() if "drizzle" in name)
    for shown in (text, drizzle):
        if re.search(r"""["'](sqlite|turso)""", shown):
            return "SQLite"
        if re.search(r"""["']postgres""", shown):
            return "Postgres"
    if file.startswith("supabase/") or "/supabase/" in file:
        return "Postgres"
    return "SQLite" if any("d1_databases" in text for text in settings.values()) else None


def _try(folder, files, kind):
    """Run the files on an empty database. Return what is wrong."""
    if not kind or not all(name.endswith(".sql") for name in files):
        raise scans.NotRunError("buildmax does not know this kind of migration.")
    if kind == "Postgres":
        return _postgres(folder, files)
    # D1 is SQLite too.
    database = sqlite3.connect(":memory:")
    database.execute("PRAGMA foreign_keys = ON")
    for file in files:
        try:
            database.executescript(scans.read(folder, file))
        except sqlite3.Error as error:  # noqa: PERF203 - each one needs the ones before it.
            return f"{file} fails on an empty database: {error}"
    return ""


def _postgres(folder, files):
    """Do that with a new Postgres that only a temporary folder can reach."""
    if not shutil.which("initdb"):
        raise scans.NotRunError(
            "it needs Postgres on this computer, such as from `brew install postgresql`."
        )
    # Without its settings, no command can end up at another database.
    env = {name: value for name, value in os.environ.items() if not name.startswith("PG")}
    with tempfile.TemporaryDirectory() as temp:
        data = os.path.join(temp, "data")
        control = ["pg_ctl", "-D", data, "-w", "-l", os.path.join(temp, "log")]
        options = f"-F -k {temp} -c listen_addresses="
        for command in (
            ["initdb", "-D", data, "-U", "postgres", "-A", "trust", "--no-sync"],
            [*control, "-o", options, "start"],
        ):
            done = scans.call(command, temp, env)
            if done.returncode:
                raise scans.NotRunError(f"Postgres did not start. {run_tests.short(done.stdout)}")
        try:
            tool = ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", temp, "-U", "postgres"]
            for file in files:
                done = scans.call([*tool, "-d", "postgres", "-f", file], folder, env)
                if done.returncode and SUPABASE.search(done.stdout):
                    raise scans.NotRunError(
                        f"{file} needs what only Supabase has. `supabase db reset` tries it."
                    )
                if done.returncode:
                    return f"{file} fails on an empty database: {run_tests.short(done.stdout)}"
        finally:
            scans.call([*control, "-m", "immediate", "stop"], temp, env)
    return ""


def _is_automatic(folder):
    """Return whether the files show that a build or workflow runs migrations on the live database."""
    texts = [
        scans.read(folder, name)
        for name in run_tests.tracked(folder)
        if name.startswith(".github/workflows/")
    ]
    scripts = json.loads(scans.read(folder, "package.json") or "{}").get("scripts", {})
    own = [re.escape(name) for name, text in scripts.items() if RUNS.search(text)]
    called = re.compile("|".join([RUNS.pattern, *(rf"run {name}(?![\w:-])" for name in own)]))
    texts += [scripts.get(name, "") for name in ("prebuild", "build", "postbuild", "vercel-build")]
    return any(map(called.search, texts))


def _commands(here, file, settings, kind):
    """Return the commands by which the user changes the live database, and makes its backup."""
    project = os.path.basename(here.folder)
    copy = f"~/{project}-{here.feature}-backup.sql"
    d1 = re.search(r"""database_name"?\s*[:=]\s*["']([^"']+)""", "".join(settings.values()))
    if d1 and kind != "Postgres":
        return (
            f"npx wrangler d1 migrations apply {d1[1]} --remote",
            f"npx wrangler d1 export {d1[1]} --remote --output {copy}",
        )
    if "supabase/" in file:
        return "supabase db push", f"supabase db dump --linked --data-only -f {copy}"
    apply = "npx drizzle-kit migrate" if "drizzle" in "".join(settings) else "the migration"
    apply = "npx prisma migrate deploy" if "prisma/" in file else apply
    return apply, f'pg_dump "<address of the live database>" > {copy}'


def need_backup(words, id):
    """Refuse the user's yes without a finished backup."""
    found = re.match(r"backup:\s*(\S.*)", words.strip(), re.IGNORECASE)
    path = os.path.expanduser(found[1].strip("`'\"")) if found else ""
    if not os.path.isfile(path) or not os.path.getsize(path):
        raise StateError(
            f"This deletes live data, so it needs a finished backup: `/buildmax:cancel {id} backup: "
            f"<file>`. {f'There is nothing in {path}.' if path else ''}"
        )
    if time.time() - os.path.getmtime(path) > BACKUP:
        raise StateError(f"The backup {path} is not of the last 24 hours. Make a new one.")
