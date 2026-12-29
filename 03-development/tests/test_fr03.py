"""[FR-03] Failing tests for API key authentication (TEST_SPEC.md, FR-03 cases 1-9).

HTTP cases run in-process with the lifespan entered (helpers shared with test_fr01).
Cases 5 and 9 run the CLI as a child process; case 3 calls the same entry point
in-process, so that its code is also measured by coverage. Nothing is mocked: keys are
real rows in a function-scoped SQLite file, and compare_digest is only wrapped.

Names the SAD leaves open, fixed here for the GREEN step:
# GREEN TODO: taskq_api.__main__ must have main(argv: list[str]) -> int, returning the exit
#   code; settings (TASKQ_DB_URL) are read when it is called.
# GREEN TODO: `key create --scope <scope>` prints the key as the last word of stdout.
# GREEN TODO: taskq_api.service.auth must have key_matches(presented: str, stored_hash: str)
#   -> bool, comparing SHA-256 hex digests through the attribute hmac.compare_digest
#   (`import hmac`, not `from hmac import ...`); authentication of a request must use it.
# GREEN TODO: GET /healthz and GET /readyz must exist and return 200 while the database is
#   up. The "migration at head" half of /readyz belongs to FR-07 and FR-09; when it arrives,
#   the database of the /readyz case must be stamped to head.
"""

import asyncio
import hashlib
import hmac
import logging
import os
import runpy
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import event, select
from sqlalchemy.engine import Engine
from test_fr01 import AMPLE_TOKENS, EPOCH, PROBLEM_JSON, Api, Database

from taskq_api.__main__ import main
from taskq_api.app import create_app
from taskq_api.repository.orm import Base
from taskq_api.service import auth

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOT = PROJECT_ROOT / "03-development" / "src"
CLI_TIMEOUT_S = 60
VALID_KEY = "a-real-key"


def _sha256(plaintext):
    return hashlib.sha256(plaintext.encode()).hexdigest()


def _printed_key(output):
    """The key is the last word the create command prints."""
    words = output.split()
    assert words, "key create printed nothing"
    return words[-1]


class KeyDatabase(Database):
    """Adds direct access to the api_keys table."""

    def add_api_key(self, plaintext, scope="read", revoked_at=None):
        """Insert a key row, with its bucket, for a plaintext the test chooses."""
        key_id = str(uuid.uuid4())
        self.insert("api_keys", id=key_id, key_hash=_sha256(plaintext), scope=scope,
                    created_at=EPOCH, revoked_at=revoked_at)
        self.insert("rate_buckets", key_id=key_id, tokens=float(AMPLE_TOKENS),
                    updated_at=datetime.now(timezone.utc), rejected_total=0)

    def revoke(self, plaintext, revoked_at):
        table = Base.metadata.tables["api_keys"]
        with self.engine.begin() as connection:
            changed = connection.execute(
                table.update().where(table.c.key_hash == _sha256(plaintext))
                .values(revoked_at=revoked_at))
        assert changed.rowcount == 1

    def task_status(self, task_id):
        (status,) = [row["status"] for row in self.rows("tasks") if row["id"] == task_id]
        return str(status)

    def rows(self, table_name):
        with self.engine.connect() as connection:
            query = select(Base.metadata.tables[table_name])
            return [dict(row) for row in connection.execute(query).mappings()]


class KeyApi(Api):
    """Client that sends exactly the given X-API-Key header, or none for None."""

    def send(self, method, url, api_key=None, **kwargs):
        headers = {} if api_key is None else {"X-API-Key": api_key}
        return self.runner.run(self._send(method, url, headers, kwargs))

    async def _send(self, method, url, headers, kwargs):
        transport = httpx.ASGITransport(app=self.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, url, headers=headers, **kwargs)


@pytest.fixture
def db(tmp_path, monkeypatch):
    """An empty database: each test creates the keys it needs."""
    url = f"sqlite:///{tmp_path / 'taskq.db'}"
    monkeypatch.setenv("TASKQ_DB_URL", url)
    monkeypatch.setenv("TASKQ_RATE_BURST", str(AMPLE_TOKENS))
    database = KeyDatabase(url)
    yield database
    database.engine.dispose()


@pytest.fixture
def api(db):
    client = KeyApi(create_app())
    client.start()
    yield client
    client.stop()


@pytest.fixture
def key_lookups():
    """Every SQL statement on api_keys, on any engine."""
    statements = []

    def record(connection, cursor, statement, parameters, context, executemany):
        if "api_keys" in statement:
            statements.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    yield statements
    event.remove(Engine, "before_cursor_execute", record)


def _assert_unauthenticated(response):
    """The full 401 problem document."""
    assert response.status_code == 401
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert body["type"] == "/errors/unauthenticated"
    assert body["status"] == 401
    assert body["title"]
    assert body["detail"]


# --- requests without a usable key ------------------------------------------

@pytest.mark.parametrize("api_key,route,expected_status", [("", "GET /v1/tasks", "401")])
def test_fr03_missing_api_key_returns_401_problem_json(
        api, db, api_key, route, expected_status):
    method, url = route.split()
    response = api.send(method, url)
    result_status = response.status_code
    result_content_type = response.headers["content-type"]
    assert result_status == int(expected_status)
    assert result_content_type == "application/problem+json"
    _assert_unauthenticated(response)
    # An empty header is as good as none.
    _assert_unauthenticated(api.send(method, url, api_key))

    # Every /v1 operation the app declares, against a task that exists.
    task_id = db.add_task()
    operations = [(verb.upper(), path)
                  for path, item in api.app.openapi()["paths"].items() if path.startswith("/v1/")
                  for verb in item]
    assert len(operations) >= 6
    for verb, path in operations:
        content = {"json": {"command": "echo hello"}} if verb == "POST" else {}
        rejected = api.send(verb, path.replace("{task_id}", task_id), **content)
        assert rejected.status_code == int(expected_status), f"{verb} {path}"
        _assert_unauthenticated(rejected)
    (task,) = db.rows("tasks")
    assert (task["id"], task["status"]) == (task_id, "pending")


@pytest.mark.parametrize("api_key,route,expected_status",
                         [("not-a-real-key", "GET /v1/tasks", "401")])
def test_fr03_invalid_api_key_returns_401_problem_json(
        api, db, api_key, route, expected_status):
    method, url = route.split()
    db.add_api_key(VALID_KEY)
    assert api.send(method, url, VALID_KEY).status_code == 200
    response = api.send(method, url, api_key)
    result_status = response.status_code
    assert result_status == int(expected_status)
    result_problem_type = response.json()["type"]
    assert result_problem_type == "/errors/unauthenticated"
    _assert_unauthenticated(response)
    assert api_key not in response.text
    # A leaked hash is not a key, and a non-ASCII header is a wrong key, not a crash.
    _assert_unauthenticated(api.send(method, url, _sha256(VALID_KEY)))
    _assert_unauthenticated(api.send(method, url, b"k\xe9y"))


@pytest.mark.parametrize("revoked_at,expected_status", [("2026-01-01T00:00:00", "401")])
def test_fr03_revoked_key_returns_401(api, db, revoked_at, expected_status):
    db.add_api_key(VALID_KEY)
    assert api.send("GET", "/v1/tasks", VALID_KEY).status_code == 200
    db.revoke(VALID_KEY, datetime.fromisoformat(revoked_at).replace(tzinfo=timezone.utc))
    response = api.send("GET", "/v1/tasks", VALID_KEY)
    result_status = response.status_code
    assert result_status == int(expected_status)
    result_problem_type = response.json()["type"]
    assert result_problem_type == "/errors/unauthenticated"
    _assert_unauthenticated(response)
    # AC-3.5: any non-null revoked_at revokes the key, also one in the future.
    db.revoke(VALID_KEY, datetime.now(timezone.utc) + timedelta(days=1))
    _assert_unauthenticated(api.send("GET", "/v1/tasks", VALID_KEY))


# --- storage and comparison -------------------------------------------------

@pytest.mark.parametrize("scope,hash_length", [("write", "64")])
def test_fr03_key_stored_as_sha256_64_hex_without_plaintext(db, capsys, scope, hash_length):
    # In-process on purpose: coverage cannot see the child processes of cases 5 and 9.
    assert main(["key", "create", "--scope", scope]) == 0
    plaintext = _printed_key(capsys.readouterr().out)
    (stored,) = db.rows("api_keys")
    result_key_hash = stored["key_hash"]
    result_sha256_of_plaintext = _sha256(plaintext)
    assert len(result_key_hash) == 64
    assert len(result_key_hash) == int(hash_length)
    assert result_key_hash == result_sha256_of_plaintext
    result_plaintext_hits = sum(plaintext in str(value)
                                for table_name in Base.metadata.tables
                                for row in db.rows(table_name)
                                for value in row.values())
    assert result_plaintext_hits == 0
    assert stored["scope"] == scope
    assert stored["revoked_at"] is None


@pytest.mark.parametrize("presented,stored", [("abc", "abd")])
def test_fr03_key_comparison_uses_hmac_compare_digest(api, db, monkeypatch, presented, stored):
    compared = []
    genuine = hmac.compare_digest

    def recording(a, b):
        compared.append({value if isinstance(value, str) else bytes(value).decode("latin-1")
                         for value in (a, b)})
        return genuine(a, b)

    monkeypatch.setattr(hmac, "compare_digest", recording)
    result_match = auth.key_matches(presented, _sha256(stored))
    result_compare_digest_calls = len(compared)
    assert result_compare_digest_calls >= 1
    assert result_match == False  # noqa: E712 - TEST_SPEC predicate FR-03-S08
    assert auth.key_matches(stored, _sha256(stored)) is True

    # The request path goes through the same comparison.
    db.add_api_key(VALID_KEY)
    compared.clear()
    assert api.send("GET", "/v1/tasks", VALID_KEY).status_code == 200
    assert {_sha256(VALID_KEY)} in compared


# --- key create -------------------------------------------------------------

@pytest.mark.parametrize("command,scope",
                         [("python -m taskq_api key create --scope write", "write")])
@pytest.mark.parametrize("subprocess_mode,shared_state", [("out_of_process", "sqlite_file")])
def test_fr03_key_create_cli_prints_plaintext_once_with_scope(
        db, command, scope, subprocess_mode, shared_state):
    # Out of process, launch="as_stated": the installed package, without PYTHONPATH.
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    completed = subprocess.run(command.split(), cwd=PROJECT_ROOT, env=env, check=False,
                               capture_output=True, text=True, timeout=CLI_TIMEOUT_S)
    result_exit_code = completed.returncode
    assert result_exit_code == 0, completed.stderr
    plaintext = _printed_key(completed.stdout)
    result_plaintext_occurrences = (completed.stdout + completed.stderr).count(plaintext)
    assert result_plaintext_occurrences == 1
    (stored,) = db.rows("api_keys")
    assert stored["key_hash"] == _sha256(plaintext)
    result_stored_scope = str(stored["scope"])
    assert result_stored_scope == scope


@pytest.mark.parametrize("scope,persisted_hits", [("admin", "0")])
def test_nfr04_api_key_plaintext_never_persisted(
        api, db, tmp_path, caplog, capfd, scope, persisted_hits):
    # Out of process: the child shares the SQLite file, and any file it writes to its
    # working directory lands in tmp_path, which is searched below.
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SOURCE_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["TASKQ_LOG_LEVEL"] = "DEBUG"
    completed = subprocess.run(
        [sys.executable, "-m", "taskq_api", "key", "create", "--scope", scope],
        cwd=tmp_path, env=env, check=False, capture_output=True, text=True,
        timeout=CLI_TIMEOUT_S)
    assert completed.returncode == 0, completed.stderr
    plaintext = _printed_key(completed.stdout)

    # Use the key, so that the service has had the chance to log or store it.
    caplog.set_level(logging.DEBUG)
    assert api.send("GET", "/v1/tasks", plaintext).status_code == 200
    db.revoke(plaintext, EPOCH)
    _assert_unauthenticated(api.send("GET", "/v1/tasks", plaintext))

    files = [path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()]
    assert any(_sha256(plaintext).encode() in content for content in files)
    result_plaintext_hits_in_db = sum(content.count(plaintext.encode()) for content in files)
    assert result_plaintext_hits_in_db == 0
    captured = capfd.readouterr()
    logs = completed.stderr + caplog.text + captured.out + captured.err
    result_plaintext_hits_in_logs = logs.count(plaintext)
    assert result_plaintext_hits_in_logs == 0
    assert result_plaintext_hits_in_db + result_plaintext_hits_in_logs == int(persisted_hits)


def test_fr03_module_entry_point_exits_with_the_command_status(db, monkeypatch, capsys):
    # What `python -m taskq_api` does, in-process so that coverage measures it.
    monkeypatch.setattr(sys, "argv", ["taskq_api", "key", "create", "--scope", "read"])
    with pytest.raises(SystemExit) as exited:
        runpy.run_module("taskq_api", run_name="__main__")
    assert exited.value.code == 0
    (stored,) = db.rows("api_keys")
    assert stored["key_hash"] == _sha256(_printed_key(capsys.readouterr().out))


def test_fr03_valid_key_reaches_the_task_run_route(api, db):
    db.add_api_key(VALID_KEY, scope="write")
    task_id = db.add_task(command="true")
    url = f"/v1/tasks/{task_id}/run"
    _assert_unauthenticated(api.send("POST", url))
    assert db.task_status(task_id) == "pending"
    assert api.send("POST", url, VALID_KEY).status_code == 202
    deadline = time.monotonic() + CLI_TIMEOUT_S
    while db.task_status(task_id) == "running" and time.monotonic() < deadline:
        api.runner.run(asyncio.sleep(0.01))
    assert db.task_status(task_id) == "done"


# --- routes without authentication ------------------------------------------

@pytest.mark.parametrize("api_key,route,expected_status",
                         [("", "/healthz", "200"), ("", "/readyz", "200")])
def test_fr03_healthz_and_readyz_require_no_api_key(
        api, db, key_lookups, api_key, route, expected_status):
    result_status = api.send("GET", route).status_code
    assert result_status == int(expected_status)
    # An empty or wrong key is not even looked at.
    assert api.send("GET", route, api_key).status_code == int(expected_status)
    assert api.send("GET", route, "not-a-real-key").status_code == int(expected_status)
    result_auth_calls = len(key_lookups)
    assert result_auth_calls == 0
    # Control: authentication does show up in key_lookups on a guarded route.
    db.add_api_key(VALID_KEY)
    key_lookups.clear()
    assert api.send("GET", "/v1/tasks", VALID_KEY).status_code == 200
    assert len(key_lookups) >= 1
