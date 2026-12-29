"""[FR-01] Failing tests for the task CRUD API (TEST_SPEC.md, FR-01 cases 1-33).

HTTP cases run in-process: httpx.ASGITransport over a fresh app whose lifespan is
entered, against a function-scoped SQLite file. Nothing in the product is mocked;
rows are seeded directly, and API keys are real rows, so the guard may be strict.

Names the SAD leaves open, fixed here for the GREEN step:
# GREEN TODO: taskq_api.app must have create_app() -> FastAPI (and app = create_app());
#   settings (TASKQ_DB_URL) are read when create_app() or the lifespan runs, not on import.
# GREEN TODO: taskq_api.repository.orm must have Base, with the SPEC.md 5.2 tables
#   tasks, task_results, api_keys and rate_buckets (plus rejected_total, SAD D-4).
# GREEN TODO: taskq_api.service.tasks must have validate_command(command: str) -> None,
#   raising an AppError whose .status is 422 when a rule of AC-1.5 is violated.
# GREEN TODO: GET /v1/tasks returns {"items": [...], "next_cursor": str | None}.
"""

import asyncio
import hashlib
import re
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError
from sqlalchemy import create_engine, event, func, insert, select, text
from sqlalchemy.engine import Engine

from taskq_api.api.schemas import TaskCreate
from taskq_api.app import create_app
from taskq_api.errors import AppError
from taskq_api.models.records import PageKey, Task, TaskStatus
from taskq_api.repository.migration_state import head_revision
from taskq_api.repository.orm import Base
from taskq_api.service.tasks import _decode_cursor, _encode_cursor, validate_command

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


# --- create -----------------------------------------------------------------

@pytest.mark.parametrize("scope,command,name,expected_status",
                         [("write", "echo hello", "job-a", "201")])
def test_fr01_post_task_valid_write_key_returns_201_with_id(
        api, db, scope, command, name, expected_status):
    response = api.request("POST", "/v1/tasks", scope, json={"command": command, "name": name})
    result_status = response.status_code
    assert result_status == int(expected_status)
    result_task_id = response.json()["id"]
    assert len(result_task_id) == 36
    assert str(uuid.UUID(result_task_id)) == result_task_id
    assert db.count("tasks", "id", result_task_id) == 1
    assert db.task_command_and_name(result_task_id) == (command, name)


@pytest.mark.parametrize("command", ["echo hello"])
@pytest.mark.parametrize("extra_field", ["tags"])
def test_fr01_task_create_model_accepts_command_and_optional_name_and_no_tags(
        command, extra_field):
    model = TaskCreate(command=command)
    result_model_command, result_model_name = model.command, model.name
    assert result_model_command == command
    assert result_model_name == None  # noqa: E711 - TEST_SPEC predicate FR-01-S04
    assert TaskCreate(command=command, name="job-a").name == "job-a"
    with pytest.raises(ValidationError) as caught:
        TaskCreate(**{"command": command, extra_field: ["x"]})
    result_error_fields = [error["loc"][0] for error in caught.value.errors()]
    assert extra_field in result_error_fields


# --- read and list ----------------------------------------------------------

@pytest.mark.parametrize("scope,command,name,expected_status",
                         [("read", "echo hello", "job-a", "200")])
def test_fr01_get_task_returns_all_fields_without_tags(
        api, db, scope, command, name, expected_status):
    task_id = db.add_task(name=name, command=command)
    response = api.request("GET", f"/v1/tasks/{task_id}", scope)
    result_status = response.status_code
    assert result_status == int(expected_status)
    body = response.json()
    result_body_command, result_body_keys = body["command"], list(body)
    assert result_body_command == command
    assert "tags" not in result_body_keys
    assert all(k in result_body_keys for k in ["id", "command", "name", "status", "created_at"])
    assert (body["id"], body["name"], body["status"]) == (task_id, name, "pending")


@pytest.mark.parametrize("status_filter,seeded_done,seeded_pending", [("done", "2", "3")])
@pytest.mark.parametrize("expected_status", ["200"])
def test_fr01_list_tasks_filters_by_status(
        api, db, status_filter, seeded_done, seeded_pending, expected_status):
    done_ids = {db.add_task(status="done", age=n) for n in range(int(seeded_done))}
    for n in range(int(seeded_pending)):
        db.add_task(status="pending", age=n)
    response = api.request("GET", "/v1/tasks", params={"status": status_filter})
    result_status = response.status_code
    assert result_status == int(expected_status)
    result_items = response.json()["items"]
    result_item_statuses = [item["status"] for item in result_items]
    assert len(result_items) == 2
    assert all(item == status_filter for item in result_item_statuses)
    assert {item["id"] for item in result_items} == done_ids


@pytest.mark.parametrize("seeded", ["3"])
@pytest.mark.parametrize("expected_status", ["200"])
def test_fr01_list_tasks_returns_newest_first(api, db, seeded, expected_status):
    # Insertion order (1, 2, 0) differs from both age orders.
    for n in range(int(seeded)):
        age = (n + 1) % int(seeded)
        db.add_task(name=f"age-{age}", age=age)
    response = api.request("GET", "/v1/tasks")
    result_status = response.status_code
    assert result_status == int(expected_status)
    result_names_in_order = [item["name"] for item in response.json()["items"]]
    result_names_newest_first = [f"age-{age}" for age in range(int(seeded))]
    assert result_names_in_order == result_names_newest_first


@pytest.mark.parametrize("seeded", ["3"])
@pytest.mark.parametrize("expected_status", ["200"])
def test_fr01_list_tasks_items_carry_no_tags(api, db, seeded, expected_status):
    for n in range(int(seeded)):
        db.add_task(age=n)
    response = api.request("GET", "/v1/tasks")
    result_status = response.status_code
    assert result_status == int(expected_status)
    items = response.json()["items"]
    assert len(items) == int(seeded)
    result_item_keys = {key for item in items for key in item}
    assert "tags" not in result_item_keys


# --- delete -----------------------------------------------------------------

@pytest.mark.parametrize("scope,task_status", [("admin", "done")])
@pytest.mark.parametrize("expected_status", ["204"])
@pytest.mark.parametrize("seeded_results", ["2"])
def test_fr01_delete_task_removes_task_and_results_returns_204_empty(
        api, db, scope, task_status, expected_status, seeded_results):
    task_id, other_id = db.add_task(status=task_status), db.add_task(status=task_status)
    db.add_results(task_id, int(seeded_results))
    db.add_results(other_id, 1)
    response = api.request("DELETE", f"/v1/tasks/{task_id}", scope)
    result_status, result_body = response.status_code, response.text
    assert result_status == int(expected_status)
    assert result_body == ""
    result_task_rows = db.count("tasks", "id", task_id)
    result_result_rows = db.count("task_results", "task_id", task_id)
    assert result_task_rows == 0
    assert result_result_rows == 0
    assert db.count("tasks", "id", other_id) == 1
    assert db.count("task_results", "task_id", other_id) == 1


@pytest.mark.parametrize("fault,seeded_results", [("error_after_result_delete", "2")])
def test_fr01_delete_task_failure_rolls_back_task_and_results(api, db, fault, seeded_results):
    task_id = db.add_task(status="done")
    db.add_results(task_id, int(seeded_results))
    db.execute(FAULTS[fault])
    result_status = api.request("DELETE", f"/v1/tasks/{task_id}", "admin").status_code
    assert result_status == 500
    result_task_rows = db.count("tasks", "id", task_id)
    result_result_rows = db.count("task_results", "task_id", task_id)
    assert result_task_rows == 1
    assert result_result_rows == int(seeded_results)


@pytest.mark.parametrize("scope,task_status", [("admin", "running")])
@pytest.mark.parametrize("expected_status", ["409"])
def test_fr01_delete_running_task_returns_409_and_keeps_task(
        api, db, scope, task_status, expected_status):
    task_id = db.add_task(status=task_status)
    response = api.request("DELETE", f"/v1/tasks/{task_id}", scope)
    result_status = response.status_code
    assert result_status == int(expected_status)
    assert response.headers["content-type"] == PROBLEM_JSON
    result_task_rows = db.count("tasks", "id", task_id)
    assert result_task_rows == 1


# --- command validation -----------------------------------------------------

@pytest.mark.parametrize("command", [""])
def test_fr01_rejects_empty_command(command):
    result_rejected = _is_rejected(command)
    assert result_rejected == True  # noqa: E712 - TEST_SPEC predicate FR-01-S18


@pytest.mark.parametrize("command_length,expected_rejected",
                         [("1000", "False"), ("1001", "True")])
def test_fr01_command_length_boundary_1000_accepted_1001_rejected(
        command_length, expected_rejected):
    result_rejected = _is_rejected("a" * int(command_length))
    assert result_rejected == bool(int(command_length) > 1000)
    assert str(result_rejected) == expected_rejected


@pytest.mark.parametrize("command_prefix,bad_codepoint", [("echo a", "0")])
def test_fr01_rejects_nul_character_in_command(command_prefix, bad_codepoint):
    result_rejected = _is_rejected(command_prefix + chr(int(bad_codepoint)))
    assert result_rejected == True  # noqa: E712


@pytest.mark.parametrize("command_prefix,bad_codepoint", [("echo a", "55296")])
def test_fr01_rejects_command_not_utf8_encodable(command_prefix, bad_codepoint):
    result_rejected = _is_rejected(command_prefix + chr(int(bad_codepoint)))
    assert result_rejected == True  # noqa: E712


@pytest.mark.parametrize("command_prefix,bad_codepoint", [
    ("echo a", "59"), ("echo a ", "124"), ("echo a ", "38"), ("echo ", "36"),
    ("echo a ", "62"), ("echo a ", "60"), ("echo ", "96"),
])
def test_fr01_rejects_each_injection_blacklist_character(command_prefix, bad_codepoint):
    result_command = command_prefix + chr(int(bad_codepoint)) + SUFFIXES[bad_codepoint]
    assert chr(int(bad_codepoint)) in result_command
    result_rejected = _is_rejected(result_command)
    assert result_rejected == True  # noqa: E712


@pytest.mark.parametrize("first_line,second_line,joiner_codepoint", [("echo a", "echo b", "10")])
def test_fr01_accepts_newline_in_command(first_line, second_line, joiner_codepoint):
    result_rejected = _is_rejected(first_line + chr(int(joiner_codepoint)) + second_line)
    assert result_rejected == False  # noqa: E712


@pytest.mark.parametrize("command", [""])
@pytest.mark.parametrize("expected_status", ["422"])
def test_fr01_invalid_body_returns_422_problem_json(api, command, expected_status):
    response = api.request("POST", "/v1/tasks", "write", json={"command": command})
    result_status = response.status_code
    result_content_type = response.headers["content-type"]
    assert result_status == int(expected_status)
    assert result_content_type == "application/problem+json"
    # One body per remaining rule, sent raw: a lone surrogate only travels as a JSON escape.
    for escaped in ("a" * 1001, "echo a\\u0000", "echo a\\ud800", "echo a; echo b"):
        rejected = api.request("POST", "/v1/tasks", "write",
                               content=f'{{"command": "{escaped}"}}'.encode(),
                               headers_extra={"Content-Type": "application/json"})
        assert rejected.status_code == int(expected_status), escaped[:20]
        assert rejected.headers["content-type"] == PROBLEM_JSON


# --- name uniqueness --------------------------------------------------------

@pytest.mark.parametrize("name", ["job-a"])
@pytest.mark.parametrize("command", ["echo b"])
@pytest.mark.parametrize("expected_status", ["409"])
def test_fr01_duplicate_name_returns_409(api, db, name, command, expected_status):
    db.add_task(name=name)
    response = api.request("POST", "/v1/tasks", "write", json={"command": command, "name": name})
    result_status = response.status_code
    assert result_status == int(expected_status)
    assert response.headers["content-type"] == PROBLEM_JSON
    result_problem_type = response.json()["type"]
    assert result_problem_type == "/errors/conflict"
    assert db.count("tasks", "name", name) == 1


@pytest.mark.parametrize("command", ["echo a"])
@pytest.mark.parametrize("posts", ["2"])
@pytest.mark.parametrize("expected_status", ["201"])
def test_fr01_omitted_name_is_not_subject_to_uniqueness(api, command, posts, expected_status):
    result_task_ids = []
    for _ in range(int(posts)):
        response = api.request("POST", "/v1/tasks", "write", json={"command": command})
        result_status = response.status_code
        assert result_status == int(expected_status)
        result_task_ids.append(response.json()["id"])
    assert len(set(result_task_ids)) == 2


# --- unknown id -------------------------------------------------------------

@pytest.mark.parametrize("route,scope", [
    ("GET /v1/tasks/{id}", "read"), ("DELETE /v1/tasks/{id}", "admin"),
])
@pytest.mark.parametrize("task_id", ["00000000-0000-0000-0000-000000000000"])
@pytest.mark.parametrize("expected_status", ["404"])
def test_fr01_unknown_task_id_returns_404_problem_json(
        api, route, scope, task_id, expected_status):
    method, path = route.split(" ")
    response = api.request(method, path.replace("{id}", task_id), scope)
    result_status = response.status_code
    assert result_status == int(expected_status)
    assert response.headers["content-type"] == PROBLEM_JSON
    result_problem_type = response.json()["type"]
    assert result_problem_type == "/errors/not-found"


# --- pagination -------------------------------------------------------------

@pytest.mark.parametrize("seeded", ["125"])
@pytest.mark.parametrize("limit,expected_status", [("50", "200")])
def test_fr01_cursor_pagination_walks_all_tasks_without_duplicates_or_gaps(
        api, db, seeded, limit, expected_status):
    # Groups of 7 share created_at, so page edges fall inside ties: id must break them.
    seeded_ids = {db.add_task(age=n // 7) for n in range(int(seeded))}
    result_all_ids, result_page_sizes, params = [], [], {"limit": limit}
    while params and len(result_page_sizes) < 5:
        response = api.request("GET", "/v1/tasks", params=params)
        result_status = response.status_code
        assert result_status == int(expected_status)
        page = response.json()
        result_all_ids += [item["id"] for item in page["items"]]
        result_page_sizes.append(len(page["items"]))
        cursor = page["next_cursor"]
        params = {"limit": limit, "cursor": cursor} if cursor else None
    assert result_page_sizes == [50, 50, 25]
    assert len(result_all_ids) == 125
    assert len(set(result_all_ids)) == 125
    assert set(result_all_ids) == seeded_ids


@pytest.mark.parametrize("seeded", ["60"])
@pytest.mark.parametrize("limit,expected_status", [("50", "200")])
@pytest.mark.parametrize("pages_requested", ["2"])
def test_fr01_cursor_pagination_issues_no_sql_offset(
        api, db, recorded_sql, seeded, limit, expected_status, pages_requested):
    for n in range(int(seeded)):
        db.add_task(age=n)
    recorded_sql.clear()
    result_page_sizes, params = [], {"limit": limit}
    for _ in range(int(pages_requested)):
        response = api.request("GET", "/v1/tasks", params=params)
        result_status = response.status_code
        assert result_status == int(expected_status)
        page = response.json()
        result_page_sizes.append(len(page["items"]))
        params = {"limit": limit, "cursor": page["next_cursor"]}
    assert result_page_sizes == [50, 10]
    task_queries = [sql for sql, _ in recorded_sql if re.search(r"\bFROM\s+tasks\b", sql)]
    assert len(task_queries) >= int(pages_requested)
    result_nonzero_offset_statement_count = sum(
        _has_nonzero_offset(sql, bound) for sql, bound in recorded_sql)
    assert result_nonzero_offset_statement_count == 0


@pytest.mark.parametrize("seeded", ["60"])
@pytest.mark.parametrize("expected_status", ["200"])
def test_fr01_list_default_limit_is_50(api, db, seeded, expected_status):
    for n in range(int(seeded)):
        db.add_task(age=n)
    response = api.request("GET", "/v1/tasks")
    result_status = response.status_code
    assert result_status == int(expected_status)
    result_items = response.json()["items"]
    assert len(result_items) == 50


@pytest.mark.parametrize("limit,expected_status", [("200", "200"), ("201", "422")])
def test_fr01_list_limit_200_accepted_201_returns_422(api, limit, expected_status):
    response = api.request("GET", "/v1/tasks", params={"limit": limit})
    result_status = response.status_code
    assert result_status == int(expected_status)
    result_limit_accepted = "items" in response.json()
    if limit == "200":
        assert result_limit_accepted == True  # noqa: E712
    if limit == "201":
        assert result_limit_accepted == False  # noqa: E712


@pytest.mark.parametrize("cursor", ["not-a-valid-cursor!"])
@pytest.mark.parametrize("expected_status", ["422"])
def test_fr01_malformed_cursor_returns_422_problem_json(api, cursor, expected_status):
    response = api.request("GET", "/v1/tasks", params={"cursor": cursor})
    result_status = response.status_code
    assert result_status == int(expected_status)
    assert response.headers["content-type"] == PROBLEM_JSON
    result_problem_type = response.json()["type"]
    assert result_problem_type == "/errors/validation"


@given(created_at=st.datetimes(timezones=st.just(timezone.utc)), task_id=st.uuids())
def test_fr01_cursor_codec_roundtrip_property(created_at, task_id):
    task = Task(id=str(task_id), command="echo", name=None, status=TaskStatus.PENDING,
                created_at=created_at)
    assert _decode_cursor(_encode_cursor(task)) == PageKey(created_at=created_at, id=str(task_id))
