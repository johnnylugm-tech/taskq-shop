"""Helpers of test_fr07.py."""

import io
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import alembic.config
import pytest
from alembic import command as alembic_command
from sqlalchemy import create_engine, inspect
from sqlalchemy.pool import NullPool


PROJECT_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_INI = PROJECT_ROOT / "alembic.ini"
CLI_TIMEOUT_S = 60
VERSION_TABLE = "alembic_version"
TASK_IDS = [f"00000000-0000-4000-8000-00000000000{n}" for n in range(3)]
# Text that a careless JSON conversion would change.
AWKWARD_TEXT = "it's \"quoted\" \\ back\\nslash\r\n\ttab \x1b[0m 100% :name 任務 é 😀 \u2028 {\"a\": [1]}"


class MigratedDatabase:
    """A SQLite file that only Alembic gives a schema."""

    def __init__(self, path):
        self.path = path
        self.url = f"sqlite:///{path}"
        self.engine = create_engine(self.url, poolclass=NullPool)

    def tables(self):
        """Application tables, sorted; Alembic's own bookkeeping table is left out."""
        return sorted(set(inspect(self.engine).get_table_names()) - {VERSION_TABLE})

    def columns(self, table_name):
        """Nullability by column name."""
        columns = inspect(self.engine).get_columns(table_name)
        return {column["name"]: column["nullable"] for column in columns}

    def primary_key(self, table_name):
        return inspect(self.engine).get_pk_constraint(table_name)["constrained_columns"]

    def foreign_keys(self, table_name):
        return {(tuple(key["constrained_columns"]), key["referred_table"])
                for key in inspect(self.engine).get_foreign_keys(table_name)}

    def indexes(self, table_name):
        return {(tuple(index["column_names"]), bool(index["unique"]))
                for index in inspect(self.engine).get_indexes(table_name)}

    def schema(self):
        return {name: (self.columns(name), self.primary_key(name), self.foreign_keys(name),
                       self.indexes(name))
                for name in self.tables()}

    def execute(self, statement, values=()):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute(statement, values)

    def insert(self, table_name, **values):
        names = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        self.execute(f"INSERT INTO {table_name} ({names}) VALUES ({marks})",
                     tuple(values.values()))

    def rows(self, table_name):
        """Every row as stored, in a fixed order."""
        with closing(sqlite3.connect(self.path)) as connection:
            connection.row_factory = sqlite3.Row
            rows = [dict(row) for row in connection.execute(f"SELECT * FROM {table_name}")]
        return sorted(rows, key=lambda row: repr(sorted(row.items())))

    def version(self):
        """The revision Alembic recorded, or None at base."""
        rows = self.rows(VERSION_TABLE)
        assert len(rows) <= 1
        return rows[0]["version_num"] if rows else None


@pytest.fixture
def make_database(tmp_path, monkeypatch):
    """Name a database file, still empty, and point TASKQ_DB_URL at it."""
    def make(file_name):
        database = MigratedDatabase(tmp_path / file_name)
        monkeypatch.setenv("TASKQ_DB_URL", database.url)
        return database

    return make


@pytest.fixture
def db(make_database):
    return make_database("taskq.db")


def _alembic(*arguments):
    """Run the alembic command line in-process, so that coverage measures the migrations."""
    try:
        alembic.config.main(argv=["-c", str(ALEMBIC_INI), *arguments])
    except SystemExit as exited:
        return exited.code
    return 0


def _upgrade(target):
    assert _alembic("upgrade", target) == 0


def _downgrade(target):
    assert _alembic("downgrade", target) == 0


def _run_as_stated(command):
    """Run the command from the project root with installed packages only, no PYTHONPATH."""
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    return subprocess.run(command.split(), cwd=PROJECT_ROOT, env=env, check=False,
                          capture_output=True, text=True, timeout=CLI_TIMEOUT_S)


def _offline_sql(direction, revisions):
    """The SQL that `alembic <direction> <revisions> --sql` prints."""
    output = io.StringIO()
    config = alembic.config.Config(str(ALEMBIC_INI), output_buffer=output)
    getattr(alembic_command, direction)(config, revisions, sql=True)
    return output.getvalue()


def _task(number, **changes):
    """A stored task; the first has no name, and every creation time has microseconds."""
    return {"id": TASK_IDS[number], "command": f"echo {number} {AWKWARD_TEXT}",
            "name": f"任務-{number}" if number else None,
            "status": ("pending", "done", "failed")[number],
            "created_at": f"2026-01-0{number + 1} 03:04:05.000{number}78", **changes}


def _result(number, **changes):
    """The values of one run, without the task it belongs to.

    Odd runs were killed: they have no exit code, and no output.
    """
    killed = number % 2 == 1
    return {"id": f"10000000-0000-4000-8000-00000000000{number}",
            "exit_code": None if killed else number,
            "stdout_tail": "" if killed else AWKWARD_TEXT,
            "stderr_tail": "" if killed else f"{number}\n",
            "duration_ms": 1000 + number,
            "finished_at": f"2026-02-0{number + 1} 23:59:59.99999{number}", **changes}


def _restored_results(db):
    """The runs inside tasks.result_json, in the shape of task_results rows, by id."""
    results = []
    for task in db.rows("tasks"):
        runs = json.loads(task["result_json"] or "[]")
        assert isinstance(runs, list)
        results += [{"task_id": task["id"], **run} for run in runs]
    return sorted(results, key=lambda result: result["id"])
