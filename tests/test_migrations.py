"""The migration check: tries on an empty database, and what may never happen without a backup."""

import os
import time
from types import SimpleNamespace

import pytest

from buildmax import migrations
from buildmax.state import StateError

FIRST = "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT);\n"
D1 = '{"name": "shop", "d1_databases": [{"binding": "DB", "database_name": "shop-db"}]}'
AUTOMATIC = '{"scripts": {"build": "npm run db:up && vite build", "db:up": "drizzle-kit migrate"}}'


@pytest.fixture
def project(repo):
    """Return a function that adds files to main, then others to the feature, and checks these."""

    def check(before, after):
        for files in (before, after):
            for name, text in files.items():
                path = repo.folder / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            if files is before:
                repo.git("add", ".")
                repo.git("commit", "-q", "--allow-empty", "-m", "main")
                main = repo.git("rev-parse", "HEAD")
        repo.git("add", ".")
        repo.git("commit", "-q", "-m", "feature")
        ran = []

        def run(_, check, **inputs):
            ran.append(inputs["files"])
            check()

        here = SimpleNamespace(folder=str(repo.folder), main=main, feature="feature")
        problems, line = migrations.check(here, SimpleNamespace(root=str(repo.folder), run=run))
        return SimpleNamespace(problems=problems, line=line, ran=ran)

    return check


def test_a_feature_without_a_migration_skips_the_check(project):
    done = project({"migrations/0001_first.sql": FIRST}, {"src/app.ts": "x"})
    assert (done.problems, done.line, done.ran) == ([], "", [])


def test_all_migrations_run_in_order_on_an_empty_database(project):
    done = project(
        {
            "drizzle/0000_first.sql": FIRST,
            "drizzle/meta/_journal.json": '{"dialect": "sqlite"}',
            "package.json": AUTOMATIC,
        },
        {"drizzle/0001_age.sql": "ALTER TABLE users ADD age INTEGER;--> statement-breakpoint\n"},
    )
    assert done.problems == []
    assert "passed on an empty database" in done.line
    assert done.ran == [["drizzle/0000_first.sql", "drizzle/0001_age.sql"]]


def test_a_migration_that_fails_goes_back_to_the_build(project):
    done = project({"wrangler.jsonc": D1}, {"migrations/0001_age.sql": "ALTER TABLE users ADD a;"})
    [problem] = done.problems
    assert problem.repair
    assert "0001_age.sql fails on an empty database: no such table: users" in problem.what


def test_a_migration_that_nothing_runs_on_the_live_database_is_for_the_user(project):
    done = project({"wrangler.jsonc": D1}, {"migrations/0001_first.sql": FIRST})
    [problem] = done.problems
    assert not problem.repair
    assert "`npx wrangler d1 migrations apply shop-db --remote`" in problem.how
    assert "backup" not in problem.how


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE users;",
        "alter table users drop name;",
        "ALTER TABLE users DROP COLUMN name;",
        "TRUNCATE users;",
        "DELETE\nFROM users;",
        'ALTER TABLE users ALTER COLUMN "full name" SET DATA TYPE integer;',
        "ALTER TABLE users MODIFY COLUMN name INT;",
    ],
)
def test_what_deletes_data_is_seen(sql):
    assert migrations.DELETES.search(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TABLE a (b INTEGER REFERENCES c(id) ON DELETE CASCADE, type TEXT);",
        "DROP INDEX a; ALTER TABLE a DROP CONSTRAINT b;",
        "ALTER TABLE a ALTER COLUMN b DROP NOT NULL, ALTER b DROP DEFAULT;",
        "ALTER TYPE mood ADD VALUE 'happy';",
    ],
)
def test_what_deletes_no_data_asks_nothing(sql):
    assert not migrations.DELETES.search(sql)


def test_a_migration_that_deletes_data_needs_a_backup_first(project):
    before = {"wrangler.toml": '[[d1_databases]]\ndatabase_name = "shop-db"\nmigrations_dir = "db"'}
    done = project({**before, "db/1.sql": FIRST}, {"db/2.sql": "DROP TABLE users;"})
    [problem] = done.problems
    assert "db/2.sql can delete data (`DROP TABLE users;`)" in problem.what
    assert "wrangler d1 export shop-db --remote --output" in problem.how
    assert "/buildmax:cancel {id} backup: " in problem.how
    assert problem.keys == {"backup": True}


def test_the_yes_counts_only_with_a_backup_of_today(tmp_path):
    copy = tmp_path / "copy.sql"
    for words in ("go on", f"backup: {copy}"):
        with pytest.raises(StateError, match="backup: <file>"):
            migrations.need_backup(words, "MIG-1.1")
    copy.write_text("INSERT")
    migrations.need_backup(f"backup: {copy}", "MIG-1.1")
    old = time.time() - 2 * 24 * 3600
    os.utime(copy, (old, old))
    with pytest.raises(StateError, match="last 24 hours"):
        migrations.need_backup(f"backup: {copy}", "MIG-1.1")


def test_a_kind_that_cannot_be_tried_has_not_passed_and_can_delete_data(project):
    done = project({}, {"db/migrations/1_first.ts": "export const up = () => {}"})
    [problem] = done.problems
    assert "could not be tried" in problem.what
    assert problem.keys == {"backup": True}


POSTGRES = {"prisma/migrations/migration_lock.toml": 'provider = "postgresql"\n'}


def test_postgres_gets_an_empty_database_of_its_own_and_never_the_live_one(
    project, opened, monkeypatch, repo
):
    programs = opened().programs
    for name in ("initdb", "pg_ctl", "psql"):
        programs.program(name, 'env | grep PG >> "$0.env"; true')
    monkeypatch.setenv("PGHOST", "live.example.com")
    done = project(
        {**POSTGRES, "package.json": '{"scripts": {"vercel-build": "prisma migrate deploy"}}'},
        {"prisma/migrations/1_first/migration.sql": FIRST},
    )
    assert done.problems == []
    [call] = programs.calls("psql")
    assert call.startswith("-X -q -v ON_ERROR_STOP=1 -h /")
    assert programs.calls("pg_ctl")[-1].endswith("stop")
    assert (programs.bin / "psql.env").read_text() == ""


def test_without_postgres_the_check_did_not_run(project, monkeypatch):
    monkeypatch.setattr(migrations.shutil, "which", lambda _: None)
    done = project(POSTGRES, {"prisma/migrations/1_first/migration.sql": FIRST})
    assert "needs Postgres on this computer" in done.problems[0].what


def test_a_second_database_does_not_lead_to_the_command_of_the_wrong_tool(project, monkeypatch):
    monkeypatch.setattr(migrations.shutil, "which", lambda _: None)
    done = project({"wrangler.jsonc": D1}, {"supabase/migrations/1_a.sql": FIRST})
    assert "`supabase db push`" in done.problems[0].how
