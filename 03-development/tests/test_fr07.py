"""[FR-07] Failing tests for the Alembic schema migration (TEST_SPEC.md, FR-07 cases 1-19).

Nothing is mocked: each test migrates SQLite files of its own and compares the rows as SQLite
stores them, without the product's column types.

Names the specification leaves open, fixed here for the GREEN step:
# GREEN TODO: alembic.ini is in the project root. migrations/env.py takes the database URL from
#   TASKQ_DB_URL, supports offline mode with literal values, and leaves existing loggers enabled.
# GREEN TODO: taskq_api.repository.migration_state must have
#   current_revision(engine: Engine) -> str | None, None before the first migration, and
#   head_revision() -> str.
# GREEN TODO: taskq_api.__main__.main(["migrate"]) must upgrade the configured database to head
#   and return 0.
# GREEN TODO: tasks.result_json holds a JSON array with one object per run (SAD D-5); its keys are
#   the task_results columns, where task_id may be left out. A single object counts as one element.
"""

import inspect as source_inspect
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

import alembic.config
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from alembic import command as alembic_command
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect
from sqlalchemy.pool import NullPool

from migrations.versions import v1_initial, v2_tags, v3_split_results
from taskq_api.__main__ import main
from taskq_api.repository import migration_state
from taskq_api.repository.orm import Base

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = PROJECT_ROOT / "alembic.ini"
CLI_TIMEOUT_S = 60

MODULES = {"v1": v1_initial, "v2": v2_tags, "v3": v3_split_results}
VERSION_TABLE = "alembic_version"
POSTGRESQL_URL = "postgresql+pg8000://user@localhost/unused"  # offline: never connected to

V1_TABLES = {"api_keys", "rate_buckets", "tasks"}
HEAD_TABLES = V1_TABLES | {"tags", "task_tags", "task_results"}

TASK_IDS = [f"00000000-0000-4000-8000-00000000000{n}" for n in range(3)]
KEY_ID = "00000000-0000-4000-8000-0000000000aa"
# Text that a careless JSON conversion would change.
AWKWARD_TEXT = "it's \"quoted\" \\ back\\nslash\r\n\ttab \x1b[0m 100% :name 任務 é 😀 \u2028 {\"a\": [1]}"


# --- helpers ----------------------------------------------------------------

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


def _revision(name):
    """The revision id of "v1", "v2" or "v3"; "base" stands for itself."""
    return MODULES[name].revision if name in MODULES else name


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


# --- revisions --------------------------------------------------------------

@pytest.mark.parametrize("revision,down_target", [("v1", "base"), ("v2", "v1"), ("v3", "v2")])
def test_fr07_three_revisions_each_have_working_downgrade(db, revision, down_target):
    script = ScriptDirectory.from_config(alembic.config.Config(str(ALEMBIC_INI)))
    newest_first = list(script.walk_revisions())
    assert [entry.revision for entry in newest_first] == [
        _revision(name) for name in ("v3", "v2", "v1")]
    # Alembic runs the very files that the architecture declares as modules.
    assert Path(script.get_revision(_revision(revision)).path).samefile(
        MODULES[revision].__file__)

    if down_target != "base":
        _upgrade(_revision(down_target))
    schema_before = db.schema()
    _upgrade(_revision(revision))
    assert db.version() == _revision(revision)
    assert db.schema() != schema_before

    result_exit_code = _alembic("downgrade", _revision(down_target))
    assert result_exit_code == 0
    expected_version = None if down_target == "base" else _revision(down_target)
    result_current_revision_is_down_target = db.version() == expected_version
    assert result_current_revision_is_down_target == True  # noqa: E712
    assert db.schema() == schema_before


@pytest.mark.parametrize("table_names", ["api_keys,rate_buckets,tasks"])
def test_fr07_v1_upgrade_creates_and_downgrade_drops_three_tables(db, table_names):
    _upgrade(_revision("v1"))
    result_tables_after_upgrade = db.tables()
    assert result_tables_after_upgrade == table_names.split(",")
    assert "result_json" in db.columns("tasks")

    _downgrade("base")
    result_tables_after_downgrade = db.tables()
    assert len(result_tables_after_downgrade) == 0


@pytest.mark.parametrize("new_tables", ["tags,task_tags"])
def test_fr07_v2_adds_tags_task_tags_and_unique_name_index(db, new_tables):
    _upgrade(_revision("v1"))
    assert not set(new_tables.split(",")) & set(db.tables())
    assert (("name",), True) not in db.indexes("tasks")

    _upgrade(_revision("v2"))
    result_tables = db.tables()
    assert all(t in result_tables for t in new_tables.split(","))
    assert set(result_tables) == V1_TABLES | set(new_tables.split(","))
    result_name_index_unique = (("name",), True) in db.indexes("tasks")
    assert result_name_index_unique == True  # noqa: E712

    # Only a name that is given has to be unique.
    db.insert("tasks", **_task(0, name=None))
    db.insert("tasks", **_task(1, name=None))
    db.execute("UPDATE tasks SET name = 'taken' WHERE id = ?", (TASK_IDS[0],))
    with pytest.raises(sqlite3.IntegrityError):
        db.insert("tasks", **_task(2, name="taken"))


@pytest.mark.parametrize("seeded_tasks", ["3"])
def test_fr07_v2_downgrade_preserves_v1_data(db, seeded_tasks):
    _upgrade(_revision("v1"))
    for number in range(int(seeded_tasks)):
        db.insert("tasks", **_task(number, result_json=json.dumps([_result(number)])))
    db.insert("api_keys", id=KEY_ID, key_hash="a" * 64, scope="read",
              created_at="2026-01-01 00:00:00.000001", revoked_at=None)
    result_tasks_before = db.rows("tasks")
    keys_before = db.rows("api_keys")

    _upgrade(_revision("v2"))
    db.insert("tags", id=1, label="urgent")
    db.insert("task_tags", task_id=TASK_IDS[0], tag_id=1)
    _downgrade(_revision("v1"))

    assert set(db.tables()) == V1_TABLES
    assert (("name",), True) not in db.indexes("tasks")
    result_tasks_after = db.rows("tasks")
    assert result_tasks_after == result_tasks_before
    assert len(result_tasks_after) == 3
    assert db.rows("api_keys") == keys_before


# --- moving the results -----------------------------------------------------

@pytest.mark.parametrize("seeded_results", ["2"])
def test_fr07_v3_upgrade_moves_result_json_into_task_results(db, seeded_results):
    _upgrade(_revision("v2"))
    results = [_result(number) for number in range(int(seeded_results))]
    # One task holds an array, one a single object, and one has never run.
    db.insert("tasks", **_task(0, result_json=json.dumps([results[0]])))
    db.insert("tasks", **_task(1, result_json=json.dumps(results[1], ensure_ascii=False)))
    db.insert("tasks", **_task(2, result_json=None))

    _upgrade(_revision("v3"))
    result_task_result_rows = db.rows("task_results")
    assert len(result_task_result_rows) == 2
    assert sorted(result_task_result_rows, key=lambda row: row["id"]) == [
        {"task_id": TASK_IDS[number], **results[number]} for number in range(2)]
    result_task_columns = db.columns("tasks")
    assert "result_json" not in result_task_columns
    assert sorted(db.rows("tasks"), key=lambda row: row["id"]) == [
        _task(number) for number in range(3)]


@pytest.mark.parametrize("seeded_results", ["2"])
def test_fr07_v3_downgrade_restores_result_json_without_data_loss(db, seeded_results):
    _upgrade(_revision("v3"))
    for number in range(3):
        db.insert("tasks", **_task(number))
    # Both runs belong to one task, so keeping only the latest would lose one.
    result_original = [{"task_id": TASK_IDS[1], **_result(number)}
                       for number in range(int(seeded_results))]
    for result in result_original:
        db.insert("task_results", **result)

    _downgrade(_revision("v2"))
    assert "task_results" not in db.tables()
    result_restored = _restored_results(db)
    assert result_restored == result_original
    assert len(result_restored) == 2
    tasks = sorted(db.rows("tasks"), key=lambda row: row["id"])
    for task in tasks:
        del task["result_json"]
    assert tasks == [_task(number) for number in range(3)]


@pytest.mark.parametrize("seeded_tasks,runs_per_task", [("3", "2")])
def test_fr07_roundtrip_downgrade_one_upgrade_head_preserves_every_column(
        db, seeded_tasks, runs_per_task):
    _upgrade("head")
    for number in range(int(seeded_tasks)):
        db.insert("tasks", **_task(number))
        for run in range(int(runs_per_task)):
            db.insert("task_results", task_id=TASK_IDS[number],
                      **_result(number * int(runs_per_task) + run))
    db.insert("api_keys", id=KEY_ID, key_hash="a" * 64, scope="admin",
              created_at="2026-01-01 00:00:00.000001", revoked_at="2026-01-02 00:00:00.000002")
    db.insert("rate_buckets", key_id=KEY_ID, tokens=1.0 / 3.0,
              updated_at="2026-01-01 00:00:00.000003", rejected_total=7)
    db.insert("tags", id=1, label="緊急")
    db.insert("task_tags", task_id=TASK_IDS[0], tag_id=1)
    result_rows_before = db.rows("task_results")
    others_before = {name: db.rows(name) for name in HEAD_TABLES - {"task_results"}}
    schema_before = db.schema()

    _downgrade("-1")
    assert db.version() == _revision("v2")
    _upgrade("head")

    result_rows_after = db.rows("task_results")
    assert result_rows_after == result_rows_before
    assert len(result_rows_after) == 6
    assert {name: db.rows(name) for name in others_before} == others_before
    assert db.schema() == schema_before


# --- commands ---------------------------------------------------------------

@pytest.mark.parametrize("second_command", ["alembic downgrade base"])
@pytest.mark.parametrize("command,launch,shared_state",
                         [("alembic upgrade head", "as_stated", "sqlite_file")])
def test_fr07_upgrade_head_and_downgrade_base_leave_no_tables(
        db, command, second_command, launch, shared_state):
    # Out of process, launch="as_stated": the installed alembic, without PYTHONPATH.
    upgraded = _run_as_stated(command)
    result_upgrade_exit_code = upgraded.returncode
    assert result_upgrade_exit_code == 0, upgraded.stderr
    assert set(db.tables()) == HEAD_TABLES

    downgraded = _run_as_stated(second_command)
    result_downgrade_exit_code = downgraded.returncode
    assert result_downgrade_exit_code == 0, downgraded.stderr
    result_leftover_tables = db.tables()
    assert len(result_leftover_tables) == 0
    assert db.version() is None


@pytest.mark.parametrize("command,launch,shared_state",
                         [("python -m taskq_api migrate", "as_stated", "sqlite_file")])
def test_fr07_migrate_command_upgrades_database_to_head(
        make_database, command, launch, shared_state):
    # Out of process, launch="as_stated": the installed package, without PYTHONPATH.
    child_database = make_database("out_of_process.db")
    assert migration_state.current_revision(child_database.engine) is None
    completed = _run_as_stated(command)
    result_exit_code = completed.returncode
    assert result_exit_code == 0, completed.stderr

    # In-process on a database of its own, so that coverage measures the same command.
    own_database = make_database("in_process.db")
    assert main(["migrate"]) == 0
    assert main(["migrate"]) == 0  # nothing left to do

    result_head = migration_state.head_revision()
    assert result_head == _revision("v3")
    for database in (child_database, own_database):
        result_current = migration_state.current_revision(database.engine)
        assert result_current == result_head
        assert database.version() == result_head
        assert set(database.tables()) == HEAD_TABLES

    _downgrade("-1")
    assert migration_state.current_revision(own_database.engine) == _revision("v2")


# --- migration files --------------------------------------------------------

@pytest.mark.parametrize("scan_root,forbidden_text", [("migrations/versions", "DROP TABLE")])
def test_fr07_downgrades_use_no_destructive_drop_table_shortcut(scan_root, forbidden_text):
    versions = Path(v1_initial.__file__).resolve().parent
    assert versions.as_posix().endswith(scan_root)
    files = [path for path in versions.glob("*.py") if path.name != "__init__.py"]
    result_files_scanned = len(files)
    assert result_files_scanned == 3
    # Upper case with single spaces, so that no spelling of the statement escapes.
    result_migration_source = " ".join(
        " ".join(path.read_text(encoding="utf-8") for path in files).upper().split())
    assert forbidden_text not in result_migration_source
    # The tables are dropped nevertheless, by the operation made for it.
    for module in MODULES.values():
        assert "op.drop_table(" in source_inspect.getsource(module.downgrade)


@pytest.mark.parametrize("mode,dialect", [("offline", "sqlite")])
def test_fr07_migrations_offline_sql_matches_expected_statements(
        make_database, monkeypatch, mode, dialect):
    online = make_database("online.db")
    _upgrade("head")
    offline = make_database("offline.db")
    assert offline.url.startswith(dialect)

    result_sql = _offline_sql("upgrade", "base:head")
    assert "CREATE TABLE task_results" in result_sql
    assert "INSERT INTO task_results" in result_sql
    for table_name in HEAD_TABLES:
        assert f"CREATE TABLE {table_name} (" in result_sql
    assert result_sql.index("CREATE TABLE task_results") < result_sql.index(
        "INSERT INTO task_results")
    downgrade_sql = _offline_sql("downgrade", "head:base")
    assert "DROP TABLE task_results" in downgrade_sql
    # The results are copied back before their table goes.
    assert "FROM task_results" in downgrade_sql[:downgrade_sql.index("DROP TABLE task_results")]
    assert offline.tables() == []  # generating SQL does not touch the database

    # The generated script does what the online migration does.
    with closing(sqlite3.connect(offline.path)) as connection:
        connection.executescript(result_sql)
    assert offline.schema() == online.schema()
    assert offline.version() == _revision("v3")
    with closing(sqlite3.connect(offline.path)) as connection:
        connection.executescript(downgrade_sql)
    assert offline.tables() == []

    # PostgreSQL gets the same steps; no server is needed to generate them.
    monkeypatch.setenv("TASKQ_DB_URL", POSTGRESQL_URL)
    postgresql_sql = _offline_sql("upgrade", "base:head")
    assert "CREATE TABLE task_results" in postgresql_sql
    assert "INSERT INTO task_results" in postgresql_sql
    assert "json_each(" not in postgresql_sql  # the SQLite spelling
    postgresql_downgrade_sql = _offline_sql("downgrade", "head:base")
    assert "FROM task_results" in postgresql_downgrade_sql
    assert "json_group_array(" not in postgresql_downgrade_sql


@pytest.mark.parametrize("table,columns", [
    ("tasks", "command,created_at,id,name,status"),
    ("api_keys", "created_at,id,key_hash,revoked_at,scope"),
    ("tags", "id,label"),
    ("task_tags", "tag_id,task_id"),
    ("task_results", "duration_ms,exit_code,finished_at,id,stderr_tail,stdout_tail,task_id"),
    ("rate_buckets", "key_id,tokens,updated_at"),
])
def test_fr07_schema_columns_match_spec_tables(db, table, columns):
    _upgrade("head")
    result_columns = db.columns(table)
    assert all(c in result_columns for c in columns.split(","))
    result_primary_key = db.primary_key(table)
    assert result_primary_key != []
    expected_primary_key = {"task_tags": {"task_id", "tag_id"}, "rate_buckets": {"key_id"}}
    assert set(result_primary_key) == expected_primary_key.get(table, {"id"})
    expected_foreign_keys = {
        "task_tags": {(("task_id",), "tasks"), (("tag_id",), "tags")},
        "task_results": {(("task_id",), "tasks")},
        "rate_buckets": {(("key_id",), "api_keys")},
    }
    assert db.foreign_keys(table) == expected_foreign_keys.get(table, set())

    # The migrated table is the one the product's model describes; tags have no model.
    model = Base.metadata.tables.get(table)
    if model is None:
        assert table in {"tags", "task_tags"}
    else:
        assert result_columns == {column.name: column.nullable for column in model.columns}
        assert {(tuple(column.name for column in index.columns), bool(index.unique))
                for index in model.indexes} <= db.indexes(table)


# Stored tails never hold NUL (the runner replaces it) and are always valid UTF-8.
TAILS = st.text(st.characters(codec="utf-8", exclude_characters="\0"), max_size=40)
RUNS = st.fixed_dictionaries({
    "exit_code": st.none() | st.integers(min_value=-(2**31), max_value=2**31 - 1),
    "stdout_tail": TAILS,
    "stderr_tail": TAILS,
})


@settings(max_examples=25, deadline=None)
@given(runs_by_task=st.lists(st.lists(RUNS, max_size=5), min_size=1, max_size=3))
def test_fr07_v3_result_data_roundtrip_property(runs_by_task):
    with tempfile.TemporaryDirectory() as directory, pytest.MonkeyPatch.context() as patch:
        db = MigratedDatabase(Path(directory) / "taskq.db")
        patch.setenv("TASKQ_DB_URL", db.url)
        _upgrade("head")
        for number, runs in enumerate(runs_by_task):
            db.insert("tasks", **_task(number))
            for index, run in enumerate(runs):
                db.insert("task_results", task_id=TASK_IDS[number],
                          **_result(0, id=f"{number}-{index}", **run))
        result_rows = db.rows("task_results")

        _downgrade(_revision("v2"))
        _upgrade("head")

        assert db.rows("task_results") == result_rows
