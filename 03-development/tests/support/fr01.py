"""Helpers of test_fr01.py."""

import asyncio
import hashlib
import re
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import create_engine, event, func, insert, select, text
from sqlalchemy.engine import Engine

from taskq_api.app import create_app
from taskq_api.errors import AppError
from taskq_api.repository.migration_state import head_revision
from taskq_api.repository.orm import Base
from taskq_api.service.tasks import validate_command

EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)
PROBLEM_JSON = "application/problem+json"
AMPLE_TOKENS = 1_000_000
# AFTER DELETE fires once the result rows are gone, whether the product deletes them
# itself or by cascade, so only a transaction rollback can bring them back.
FAULTS = {
    "error_after_result_delete": (
        "CREATE TRIGGER injected_fault AFTER DELETE ON tasks "
        "BEGIN SELECT RAISE(ABORT, 'injected fault'); END"
    )
}
# TEST_SPEC command_suffix of cases 14-20, by bad_codepoint.
SUFFIXES = {
    "59": " ls", "124": " wc", "38": " ls", "36": "HOME", "62": " out", "60": " in", "96": "id",
}


def _encode(column, value):
    """Convert a plain value to what the column type binds (UUID, Enum, str...)."""
    if value is None or isinstance(value, datetime):
        return value
    python_type = column.type.python_type
    return value if isinstance(value, python_type) else python_type(value)


class Database:
    """Direct access to the test's own SQLite file, bypassing the product."""

    def __init__(self, url):
        self.engine = create_engine(url)
        Base.metadata.create_all(self.engine)
        self._stamp_head()

    def _stamp_head(self):
        """Record the newest revision, as /readyz requires of a current schema."""
        with self.engine.begin() as connection:
            connection.execute(text(
                "CREATE TABLE IF NOT EXISTS alembic_version "
                "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"))
            connection.execute(text("DELETE FROM alembic_version"))
            connection.execute(text("INSERT INTO alembic_version VALUES (:revision)"),
                               {"revision": head_revision()})

    def insert(self, table_name, **values):
        table = Base.metadata.tables[table_name]
        row = {key: _encode(table.c[key], value) for key, value in values.items()}
        with self.engine.begin() as connection:
            connection.execute(insert(table).values(row))

    def count(self, table_name, column_name, value):
        table = Base.metadata.tables[table_name]
        column = table.c[column_name]
        query = select(func.count()).select_from(table).where(column == _encode(column, value))
        with self.engine.connect() as connection:
            return connection.scalar(query)

    def task_command_and_name(self, task_id):
        table = Base.metadata.tables["tasks"]
        query = select(table.c.command, table.c.name).where(
            table.c.id == _encode(table.c.id, task_id))
        with self.engine.connect() as connection:
            return tuple(connection.execute(query).one())

    def execute(self, ddl):
        with self.engine.begin() as connection:
            connection.execute(text(ddl))

    def add_key(self, scope):
        key_id = str(uuid.uuid4())
        key_hash = hashlib.sha256(f"key-{scope}".encode()).hexdigest()
        self.insert("api_keys", id=key_id, key_hash=key_hash, scope=scope,
                    created_at=EPOCH, revoked_at=None)
        self.insert("rate_buckets", key_id=key_id, tokens=float(AMPLE_TOKENS),
                    updated_at=datetime.now(timezone.utc), rejected_total=0)

    def add_task(self, name=None, status="pending", age=0, command="echo hello"):
        """Insert a task; a larger age means an older task."""
        task_id = str(uuid.uuid4())
        self.insert("tasks", id=task_id, command=command, name=name, status=status,
                    created_at=EPOCH - timedelta(seconds=age))
        return task_id

    def add_results(self, task_id, number):
        for _ in range(number):
            self.insert("task_results", id=str(uuid.uuid4()), task_id=task_id, exit_code=0,
                        stdout_tail="", stderr_tail="", duration_ms=5, finished_at=EPOCH)


class Api:
    """Synchronous client; one task owns the app lifespan from enter to exit."""

    def __init__(self, app):
        self.app = app
        self.runner = asyncio.Runner()

    def start(self):
        self.runner.run(self._start())

    def stop(self):
        try:
            self.runner.run(self._stop())
        finally:
            self.runner.close()

    async def _start(self):
        self.started, self.stopping = asyncio.Event(), asyncio.Event()
        self.lifespan = asyncio.create_task(self._own_lifespan())
        waiter = asyncio.create_task(self.started.wait())
        await asyncio.wait({self.lifespan, waiter}, return_when=asyncio.FIRST_COMPLETED)
        if self.lifespan.done():
            waiter.cancel()
            self.lifespan.result()

    async def _own_lifespan(self):
        async with self.app.router.lifespan_context(self.app):
            self.started.set()
            await self.stopping.wait()

    async def _stop(self):
        self.stopping.set()
        await self.lifespan

    def request(self, method, url, scope="read", **kwargs):
        return self.runner.run(self._request(method, url, scope, kwargs))

    async def _request(self, method, url, scope, kwargs):
        transport = httpx.ASGITransport(app=self.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers = {"X-API-Key": f"key-{scope}", **kwargs.pop("headers_extra", {})}
            return await client.request(method, url, headers=headers, **kwargs)


@pytest.fixture
def db(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'taskq.db'}"
    monkeypatch.setenv("TASKQ_DB_URL", url)
    monkeypatch.setenv("TASKQ_RATE_BURST", str(AMPLE_TOKENS))
    database = Database(url)
    for scope in ("read", "write", "admin"):
        database.add_key(scope)
    yield database
    database.engine.dispose()


@pytest.fixture
def api(db):
    client = Api(create_app())
    client.start()
    yield client
    client.stop()


@pytest.fixture
def recorded_sql():
    """(statement, parameters) of every cursor execution, on any engine."""
    recorded = []

    def record(connection, cursor, statement, parameters, context, executemany):
        recorded.append((statement, parameters))

    event.listen(Engine, "before_cursor_execute", record)
    yield recorded
    event.remove(Engine, "before_cursor_execute", record)


def _has_nonzero_offset(statement, parameters):
    """True when an OFFSET (or `LIMIT offset, n`) of the statement is not 0."""
    pattern = r"\bOFFSET\s+([^\s,)]+)|\bLIMIT\s+([^\s,)]+)\s*,"
    for match in re.finditer(pattern, statement, re.IGNORECASE):
        token = match.group(1) or match.group(2)
        if token == "?":
            value = parameters[statement[: match.start(match.lastindex)].count("?")]
        elif token.startswith(":"):
            value = parameters[token[1:]]
        else:
            value = token
        if str(value) != "0":
            return True
    return False


def _is_rejected(command):
    """Whether validation refuses the command with a 422 domain error."""
    try:
        validate_command(command)
    except AppError as error:
        assert error.status == 422
        return True
    return False
