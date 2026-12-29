"""[FR-06] Failing tests for persistence and transactions (TEST_SPEC.md, FR-06 cases 1-11).

Nothing is mocked: each test has a SQLite file of its own (helpers shared with test_fr01 and
test_fr03), and sessions and statements are only observed. Cases 1 and 4 read the source.

Names the SAD leaves open, fixed here for the GREEN step:
# GREEN TODO: load_settings() must read TASKQ_DB_POOL_SIZE (default 5), and open_engine() must
#   pass it on as pool_size, together with pool_pre_ping=True.
# GREEN TODO: taskq_api.__main__.main(["seed"]) must insert the sample tasks through
#   taskq_api.service.admin and return 0. It adds no API key, and hence no rate bucket.
"""

import ast
import importlib
import inspect
import os
import pkgutil
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateIndex, CreateTable
from test_fr01 import AMPLE_TOKENS, EPOCH, Api
from test_fr03 import KeyDatabase

import taskq_api
from taskq_api.__main__ import main
from taskq_api.app import create_app
from taskq_api.config import load_settings
from taskq_api.models.records import Task, TaskStatus
from taskq_api.repository.orm import Base
from taskq_api.repository.session import open_engine, open_unit_of_work
from taskq_api.service.tasks import validate_command

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CLI_TIMEOUT_S = 60

SESSION_NAMES = {"Session", "sessionmaker", "scoped_session", "AsyncSession", "_session"}
SQL_TEXT = re.compile(
    r"\bSELECT\b.*\bFROM\b|\bINSERT\s+INTO\b|\bUPDATE\b.*\bSET\b|\bDELETE\s+FROM\b"
    r"|\bWHERE\b|\bORDER\s+BY\b|\b(CREATE|ALTER|DROP)\s+(TABLE|INDEX)\b",
    re.IGNORECASE | re.DOTALL)


# --- helpers ----------------------------------------------------------------

@pytest.fixture
def make_database(tmp_path, monkeypatch):
    """Create a database file with all tables and point TASKQ_DB_URL at it."""
    databases = []
    monkeypatch.setenv("TASKQ_RATE_BURST", str(AMPLE_TOKENS))

    def make(file_name):
        url = f"sqlite:///{tmp_path / file_name}"
        monkeypatch.setenv("TASKQ_DB_URL", url)
        databases.append(KeyDatabase(url))
        return databases[-1]

    yield make
    for database in databases:
        database.engine.dispose()


@pytest.fixture
def db(make_database):
    return make_database("taskq.db")


@pytest.fixture
def api(db):
    for scope in ("read", "write"):
        db.add_key(scope)
    client = Api(create_app())
    client.start()
    yield client
    client.stop()


@pytest.fixture
def uow(db):
    """A unit of work on the product's own engine."""
    with open_engine(load_settings()) as engine, open_unit_of_work(engine) as unit:
        yield unit


@pytest.fixture
def sessions():
    """The session of every transaction that begins; kept alive, so identities are unique."""
    begun = []

    def record(session, transaction, connection):
        begun.append(session)

    event.listen(Session, "after_begin", record)
    yield begun
    event.remove(Session, "after_begin", record)


@pytest.fixture
def statements():
    """Every SQL statement executed, on any engine."""
    executed = []

    def record(connection, cursor, statement, parameters, context, executemany):
        executed.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    yield executed
    event.remove(Engine, "before_cursor_execute", record)


def _set_or_unset(monkeypatch, name, value):
    """The empty Inputs stand for variables that are not set."""
    if value:
        monkeypatch.setenv(name, value)
    else:
        monkeypatch.delenv(name, raising=False)


def _new_task(name):
    return Task(id=str(uuid.uuid4()), command="echo hello", name=name,
                status=TaskStatus.PENDING, created_at=EPOCH)


def _parse_sources(scan_root):
    return {source: ast.parse(source.read_text(encoding="utf-8"))
            for source in sorted((PROJECT_ROOT / scan_root).rglob("*.py"))}


def _session_references(tree):
    """Imports of sqlalchemy, and any use of a session by name, attribute or annotation."""
    found = []
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or "", *(alias.name for alias in node.names)]
        elif isinstance(node, ast.Name):
            names = [node.id]
        elif isinstance(node, ast.Attribute):
            names = [node.attr]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            names = [node.value]  # a quoted annotation such as "Session"
        found += [f"{node.lineno}: {name}" for name in names
                  if name in SESSION_NAMES or re.match(r"sqlalchemy(\.|$)", name)]
    return found


def _is_built_string(node):
    """True for an f-string with values, `+`, `%`, `.format()` and `.join()`."""
    if isinstance(node, ast.JoinedStr):
        return any(isinstance(part, ast.FormattedValue) for part in node.values)
    if isinstance(node, ast.BinOp):
        return isinstance(node.op, (ast.Add, ast.Mod))
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"format", "join"})


def _is_raw_sql_call(node):
    """True for text(...) and exec_driver_sql(...), which take SQL as a string."""
    if not isinstance(node, ast.Call):
        return False
    called = node.func
    name = called.attr if isinstance(called, ast.Attribute) else getattr(called, "id", "")
    return name in {"text", "exec_driver_sql"}


def _imports_sqlalchemy(tree):
    return any(name.split(".")[0] == "sqlalchemy" for node in ast.walk(tree)
               for name in ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                            else [node.module or ""] if isinstance(node, ast.ImportFrom) else []))


def _string_built_sql(tree):
    """SQL text assembled from parts, and raw SQL calls whose SQL is not a plain literal.

    Only a module that imports sqlalchemy can make raw SQL calls; elsewhere `text` is a
    name like any other.
    """
    found = []
    has_sqlalchemy = _imports_sqlalchemy(tree)
    for node in ast.walk(tree):
        if _is_built_string(node):
            literal = " ".join(part.value for part in ast.walk(node)
                               if isinstance(part, ast.Constant) and isinstance(part.value, str))
            if SQL_TEXT.search(literal):
                found.append(f"{node.lineno}: built SQL")
        if has_sqlalchemy and _is_raw_sql_call(node):
            sql = node.args[0] if node.args else None
            if not (isinstance(sql, ast.Constant) and isinstance(sql.value, str)):
                found.append(f"{node.lineno}: raw SQL that is not a literal")
    return found


# --- source rules -----------------------------------------------------------

@pytest.mark.parametrize("scan_root", ["03-development/src/taskq_api/service"])
def test_fr06_business_layer_holds_no_session(uow, scan_root):
    # Control: the scan sees each way of holding a session.
    for planted in ("from sqlalchemy.orm import Session", "import sqlalchemy",
                    "from taskq_api.repository.session import Session",
                    "def f(s: 'Session'): ...", "uow._session.commit()"):
        assert _session_references(ast.parse(planted)), planted

    trees = _parse_sources(scan_root)
    result_files_scanned = len(trees)
    assert result_files_scanned > 0
    # All data access goes through repository/, so no other module may reach the database
    # either: the api layer, the app factory and the command line are held to the same rule.
    package_root = PROJECT_ROOT / Path(scan_root).parent
    trees.update({source: tree
                  for source, tree in _parse_sources(Path(scan_root).parent).items()
                  if source.relative_to(package_root).parts[0] != "repository"})
    result_session_references = [f"{source.name}:{reference}" for source, tree in trees.items()
                                 for reference in _session_references(tree)]
    assert len(result_session_references) == 0, result_session_references

    # What the service does receive offers no session either.
    public = [name for name in dir(uow) if not name.startswith("_")]
    assert not [name for name in public if isinstance(getattr(uow, name), Session)]


@pytest.mark.parametrize("scan_root", ["03-development/src"])
def test_fr06_no_string_built_sql_in_data_access(scan_root):
    # Control: the scan sees each way of building SQL, and accepts bound parameters.
    for planted in ("q = f'SELECT * FROM tasks WHERE id = {i}'", "q = 'DELETE FROM ' + table",
                    "q = 'SELECT a FROM t WHERE id = %s' % i", "s.execute(text(query))",
                    "q = 'UPDATE t SET a = {}'.format(a)", "c.exec_driver_sql(f'PRAGMA {p}')"):
        assert _string_built_sql(ast.parse(f"import sqlalchemy\n{planted}")), planted
    assert not _string_built_sql(ast.parse(
        "import sqlalchemy\ns.execute(text('SELECT a FROM t WHERE id = :id'), {'id': i})"))

    trees = _parse_sources(scan_root)
    result_files_scanned = len(trees)
    assert result_files_scanned > 0
    result_hits = [f"{source.name}:{hit}" for source, tree in trees.items()
                   for hit in _string_built_sql(tree)]
    assert len(result_hits) == 0, result_hits


# --- transaction boundary ---------------------------------------------------

@pytest.mark.parametrize("name", ["job-a"])
def test_fr06_request_session_commits_on_success(db, api, uow, sessions, name):
    with uow.transaction() as repositories:
        repositories.tasks.add(_new_task(name))
        # Nothing is visible to others before the block ends.
        assert db.count("tasks", "name", name) == 0
    result_rows_after = db.count("tasks", "name", name)
    assert result_rows_after == 1

    # An API request: authentication, rate limit and insert all use one session.
    sessions.clear()
    response = api.request("POST", "/v1/tasks", scope="write",
                           json={"command": "echo hello", "name": "job-over-http"})
    assert response.status_code == 201
    assert len({id(session) for session in sessions}) == 1
    assert db.count("tasks", "name", "job-over-http") == 1

    # The same holds for every other route that reaches the database. The task to run is
    # already running, so that no background run adds a session of its own.
    db.add_key("admin")
    task_id = db.add_task(name="job-to-read")
    running_id = db.add_task(name="job-running", status="running")
    for method, url, scope, expected_status in (
            ("GET", "/v1/tasks", "read", 200),
            ("GET", f"/v1/tasks/{task_id}", "read", 200),
            ("GET", f"/v1/tasks/{task_id}/runs", "read", 200),
            ("POST", f"/v1/tasks/{running_id}/run", "write", 409),
            ("DELETE", f"/v1/tasks/{task_id}", "admin", 204),
            ("GET", "/v1/metrics", "admin", 200),
            ("GET", "/readyz", "read", 200)):
        sessions.clear()
        response = api.request(method, url, scope=scope)
        assert response.status_code == expected_status, (method, url)
        assert len({id(session) for session in sessions}) == 1, (method, url)


@pytest.mark.parametrize("name,fault", [("job-a", "raise_after_insert")])
def test_fr06_request_session_rolls_back_on_exception(db, uow, name, fault):
    task = _new_task(name)
    with pytest.raises(RuntimeError, match=fault):
        with uow.transaction() as repositories:
            repositories.tasks.add(task)
            assert repositories.tasks.get(task.id) == task  # the insert did happen
            raise RuntimeError(fault)
    result_rows_after = db.count("tasks", "name", name)
    assert result_rows_after == 0

    # The unit of work is usable again, and the failed insert does not come back.
    with uow.transaction() as repositories:
        repositories.tasks.add(_new_task("job-b"))
    assert [row["name"] for row in db.rows("tasks")] == ["job-b"]


# --- statement count --------------------------------------------------------

# SPEC_AMBIGUITY: no endpoint returns tasks with embedded relations (SRS FR-01-deferred-6,
# ADR-003), so the relation read is task -> results: a run history, and a list whose tasks
# all have results. A lazy load on either path adds statements per row.
@pytest.mark.parametrize("small_rows,large_rows", [("1", "20")])
def test_fr06_relationship_queries_eager_load_with_constant_statement_count(
        db, api, statements, small_rows, large_rows):
    task_id = db.add_task(name="with-history")
    db.add_results(task_id, 1)

    def read_all(expected_rows):
        """Statements used by the list and by the history, each returning expected_rows."""
        counts = []
        for url in ("/v1/tasks?limit=50", f"/v1/tasks/{task_id}/runs"):
            statements.clear()
            response = api.request("GET", url)
            counts.append(len(statements))
            assert response.status_code == 200
            body = response.json()
            rows = body["items"] if isinstance(body, dict) else body
            assert len(rows) == expected_rows
        return counts

    result_statements_small = read_all(int(small_rows))
    for number in range(int(large_rows) - int(small_rows)):
        db.add_results(db.add_task(name=f"job-{number}"), 1)
        db.add_results(task_id, 1)
    result_statements_large = read_all(int(large_rows))
    assert min(result_statements_small) > 0
    assert result_statements_small == result_statements_large


# --- configuration ----------------------------------------------------------

@pytest.mark.parametrize("env_pool_size,expected_pool", [("", "5"), ("7", "7")])
def test_fr06_engine_uses_configured_pool_size_and_pre_ping(
        db, monkeypatch, env_pool_size, expected_pool):
    _set_or_unset(monkeypatch, "TASKQ_DB_POOL_SIZE", env_pool_size)
    with open_engine(load_settings()) as engine:
        result_pool_size = engine.pool.size()
        assert result_pool_size == int(expected_pool)

        # Break the idle connection behind the pool's back: only a pre-ping notices.
        with engine.connect() as connection:
            idle = connection.connection.driver_connection
        idle.close()
        pings = []
        do_ping = engine.dialect.do_ping
        monkeypatch.setattr(engine.dialect, "do_ping",
                            lambda raw: pings.append(raw) or do_ping(raw))
        with engine.connect() as connection:
            result_pre_ping = idle in pings
            assert result_pre_ping == True  # noqa: E712 - predicate FR-06-S08
            # The broken connection was replaced, so the caller never sees it.
            assert connection.scalar(select(func.count()).select_from(
                Base.metadata.tables["tasks"])) == 0


@pytest.mark.parametrize("env_url,expected_url", [
    ("", "sqlite:///./taskq.db"),
    ("sqlite:///./other.db", "sqlite:///./other.db"),
])
def test_fr06_db_url_config_default_and_env_override(monkeypatch, env_url, expected_url):
    _set_or_unset(monkeypatch, "TASKQ_DB_URL", env_url)
    settings = load_settings()
    result_db_url = settings.db_url
    assert result_db_url == expected_url
    # The engine uses it; no connection is made, so no file is created.
    with open_engine(settings) as engine:
        assert engine.url.render_as_string(hide_password=False) == expected_url


# --- one model set ----------------------------------------------------------

def _declarative_bases():
    """Every declarative base defined anywhere in the package."""
    modules = [importlib.import_module(info.name)
               for info in pkgutil.walk_packages(taskq_api.__path__, "taskq_api.")
               if not info.name.endswith("__main__")]
    return {member for module in modules for _, member in inspect.getmembers(module, inspect.isclass)
            if member.__module__.startswith("taskq_api") and "registry" in vars(member)}


def _compiled_tables(dialect_name, monkeypatch):
    """Tables whose DDL, indexes included, compiles for the product's engine on this dialect."""
    urls = {"sqlite": "sqlite:///./unused.db",
            "postgresql": "postgresql+pg8000://user@localhost/unused"}
    monkeypatch.setenv("TASKQ_DB_URL", urls[dialect_name])
    with open_engine(load_settings()) as engine:  # never connects
        assert engine.dialect.name == dialect_name
        compiled = set()
        for table in Base.metadata.sorted_tables:
            for ddl in (CreateTable(table), *map(CreateIndex, table.indexes)):
                assert str(ddl.compile(dialect=engine.dialect)).strip()
            compiled.add(table.name)
    return compiled


@pytest.mark.parametrize("first_dialect,second_dialect", [("sqlite", "postgresql")])
def test_fr06_single_orm_model_set_for_sqlite_and_postgresql(
        monkeypatch, first_dialect, second_dialect):
    bases = _declarative_bases()
    result_declarative_bases = len(bases)
    assert result_declarative_bases == 1
    assert bases == {Base}
    result_compiled_tables_sqlite = _compiled_tables(first_dialect, monkeypatch)
    result_compiled_tables_postgresql = _compiled_tables(second_dialect, monkeypatch)
    assert result_compiled_tables_sqlite == result_compiled_tables_postgresql
    assert {"tasks", "task_results", "api_keys", "rate_buckets"} <= result_compiled_tables_sqlite


# --- seed command -----------------------------------------------------------

@pytest.mark.parametrize("command,launch,shared_state",
                         [("python -m taskq_api seed", "as_stated", "sqlite_file")])
def test_fr06_seed_command_inserts_sample_tasks_and_no_api_keys(
        make_database, command, launch, shared_state):
    # Out of process, launch="as_stated": the installed package, without PYTHONPATH.
    child_database = make_database("out_of_process.db")
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    completed = subprocess.run(command.split(), cwd=PROJECT_ROOT, env=env, check=False,
                               capture_output=True, text=True, timeout=CLI_TIMEOUT_S)
    result_exit_code = completed.returncode
    assert result_exit_code == 0, completed.stderr

    # In-process on a database of its own, so that coverage measures the same command.
    own_database = make_database("in_process.db")
    assert main(["seed"]) == 0

    for database in (child_database, own_database):
        tasks = database.rows("tasks")
        result_task_rows = len(tasks)
        assert result_task_rows > 0
        for task in tasks:  # tasks a client could have created
            validate_command(task["command"])
            assert task["status"] == "pending"
        result_api_key_rows = len(database.rows("api_keys"))
        assert result_api_key_rows == 0
        assert database.rows("rate_buckets") == []
