"""[NFR-02] [NFR-03] [NFR-04] [NFR-05] Cross-cutting cases of TEST_SPEC.md, smoke and wiring.

The app is driven over httpx.ASGITransport with its lifespan entered.
"""

import asyncio
import hashlib
import logging
import os
import re
import sqlite3
import subprocess
import sys
from contextlib import closing

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session
from test_api_flows import (  # noqa: F401  (database and keys are fixtures)
    ALEMBIC_INI,
    assert_problem,
    auth,
    create,
    database,
    finished,
    keys,
    serving,
)

from taskq_api.__main__ import main
from taskq_api.app import app
from taskq_api.repository import session as session_module

ROOT = ALEMBIC_INI.parent


def run_sql(statement, **parameters):
    engine = create_engine(os.environ["TASKQ_DB_URL"])
    with engine.begin() as connection:
        result = connection.execute(text(statement), parameters)
        rows = result.fetchall() if result.returns_rows else []
    engine.dispose()
    return rows


@pytest.mark.parametrize("held,method", [("write", "DELETE")])
def test_nfr02_forbidden_response_does_not_reveal_resource_existence(keys, held, method):  # noqa: F811
    async def scenario():
        async with serving() as client:
            task_id = await create(client, keys, command="date")
            return [await client.request(method, f"/v1/tasks/{target}", headers=auth(keys, held))
                    for target in (task_id, "00000000-0000-0000-0000-000000000000")]

    existing, unknown = asyncio.run(scenario())

    assert existing.status_code == 403
    assert unknown.status_code == 403
    assert existing.json()["detail"] == unknown.json()["detail"]


@pytest.mark.parametrize("statuses,leak_count", [("401,403,404,409,422,429,500,503", "0")])
def test_nfr02_error_bodies_contain_no_trace_sql_or_path(
        keys, monkeypatch, capsys, tmp_path, statuses, leak_count):  # noqa: F811
    monkeypatch.setenv("TASKQ_RATE_PER_SEC", "0.001")
    assert main(["key", "create", "--scope", "read"]) == 0
    spent = capsys.readouterr().out.strip()
    run_sql("UPDATE rate_buckets SET tokens = 0 WHERE key_id = "
            "(SELECT id FROM api_keys WHERE key_hash = :hash)",
            hash=hashlib.sha256(spent.encode()).hexdigest())

    async def scenario():
        async with serving() as client:
            task_id = await create(client, keys, command="date", name="taken")
            read, write = auth(keys, "read"), auth(keys, "write")
            responses = [
                await client.get("/v1/tasks"),
                await client.post("/v1/tasks", json={"command": "date"}, headers=read),
                await client.get("/v1/tasks/unknown", headers=read),
                await client.post("/v1/tasks", json={"command": "date", "name": "taken"},
                                  headers=write),
                await client.post("/v1/tasks", json={"command": "date; ls"}, headers=write),
                await client.get("/v1/tasks", headers={"X-API-Key": spent}),
            ]
            run_sql("DROP TABLE task_results")  # a real SQL error inside the request
            responses.append(await client.get(f"/v1/tasks/{task_id}/runs", headers=read))
            run_sql("UPDATE alembic_version SET version_num = 'v2_tags'")
            responses.append(await client.get("/readyz"))
            return responses

    responses = asyncio.run(scenario())
    assert [r.status_code for r in responses] == [int(s) for s in statuses.split(",")]
    result_bodies = [r.text for r in responses]
    leak = re.compile(r"Traceback|File \"|\.py\b|site-packages|sqlite|sqlalchemy|task_results"
                      r"|\b(SELECT|INSERT|UPDATE|DELETE|FROM|WHERE)\b|"
                      + "|".join(re.escape(str(path)) for path in (tmp_path, ROOT)))
    result_leak_count = sum(1 for body in result_bodies if leak.search(body))

    assert len(result_bodies) == 8
    assert result_leak_count == int(leak_count), result_bodies


@pytest.mark.parametrize("fault,expected_rows", [("", "1"), ("raise_after_insert", "0")])
def test_nfr03_transaction_commits_or_rolls_back_per_request(keys, fault, expected_rows):  # noqa: F811
    raised = []

    def fail_after_insert(session, context):
        if any(type(row).__name__ == "TaskRow" for row in session.new):
            raised.append(True)
            raise RuntimeError("injected after the insert")

    async def scenario():
        async with serving() as client:
            return await client.post("/v1/tasks", json={"command": "date"},
                                     headers=auth(keys, "write"))

    if fault:
        event.listen(Session, "after_flush", fail_after_insert)
    try:
        response = asyncio.run(scenario())
    finally:
        if fault:
            event.remove(Session, "after_flush", fail_after_insert)

    assert response.status_code == (500 if fault else 201)
    assert bool(raised) == bool(fault)
    ((result_rows,),) = run_sql("SELECT COUNT(*) FROM tasks")
    assert result_rows == int(expected_rows)


@pytest.mark.parametrize("route,db_state,max_attempts", [("GET /readyz", "down", "1")])
def test_nfr03_db_connection_failure_returns_503_without_endless_retry(
        monkeypatch, route, db_state, max_attempts):
    monkeypatch.setenv("TASKQ_DB_URL", "postgresql+pg8000://taskq:pw@127.0.0.1:1/taskq")
    attempts = []

    def record(dialect, connection_record, cargs, cparams):
        attempts.append(cparams.get("port"))

    async def scenario():
        async with serving() as client, asyncio.timeout(30):
            return await client.request(*route.split())

    event.listen(Engine, "do_connect", record)
    try:
        response = asyncio.run(scenario())
    finally:
        event.remove(Engine, "do_connect", record)

    assert response.status_code == 503
    assert_problem(response, 503, "/errors/not-ready")
    assert response.json()["detail"]
    result_connect_attempts = len(attempts)
    assert result_connect_attempts == int(max_attempts)


@pytest.mark.parametrize("task_command,timeout_s", [("sleep 30", "0.5")])
def test_nfr03_task_timeout_leaves_no_orphan_process(keys, monkeypatch, task_command, timeout_s):  # noqa: F811
    monkeypatch.setenv("TASKQ_TASK_TIMEOUT", timeout_s)
    pids = []
    spawn = asyncio.create_subprocess_exec

    async def record(*args, **kwargs):
        process = await spawn(*args, **kwargs)
        pids.append(process.pid)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", record)

    def alive(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True

    async def scenario():
        async with serving() as client:
            task_id = await create(client, keys, command=task_command)
            await client.post(f"/v1/tasks/{task_id}/run", headers=auth(keys, "write"))
            assert await finished(client, keys, task_id) == "timeout"
            return [pid for pid in pids if alive(pid)]

    result_alive_pids = asyncio.run(scenario())

    assert len(pids) == 1
    assert result_alive_pids == []


@pytest.mark.parametrize("from_revision,bad_result_json", [("v2", "not-json")])
def test_nfr03_failed_migration_rolls_back_to_previous_revision(
        tmp_path, monkeypatch, from_revision, bad_result_json):
    path = tmp_path / "taskq.db"
    monkeypatch.setenv("TASKQ_DB_URL", f"sqlite:///{path}")
    command.upgrade(Config(str(ALEMBIC_INI)), f"{from_revision}_tags")
    run_sql("INSERT INTO tasks (id, command, status, created_at, result_json) "
            "VALUES ('t1', 'date', 'done', '2026-01-01 00:00:00.000000', :bad)",
            bad=bad_result_json)

    def state():
        with closing(sqlite3.connect(path)) as connection:
            (revision,), = connection.execute("SELECT version_num FROM alembic_version")
            tables = {name for (name,) in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
        return revision, tables

    result_v2_revision, _ = state()
    upgrade = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), "upgrade", "head"],
        capture_output=True, text=True, timeout=60)
    result_current_revision, result_tables = state()

    assert upgrade.returncode != 0
    assert result_current_revision == result_v2_revision
    assert "task_results" not in result_tables


@pytest.mark.parametrize("db_url,db_password,db_state,route,expected_status", [
    ("postgresql+pg8000://taskq:s3cretpw@127.0.0.1:1/taskq", "s3cretpw", "unreachable",
     "GET /readyz", "503"),
    ("postgresql+pg8000://taskq:s3cretpw@127.0.0.1:1/taskq", "s3cretpw", "up",
     "GET /v1/metrics", "200"),
])
def test_nfr04_db_url_absent_from_logs_errors_and_metrics(
        request, monkeypatch, caplog, capsys, db_url, db_password, db_state, route,
        expected_status):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("TASKQ_LOG_LEVEL", "DEBUG")
    headers = {}
    if db_state == "up":
        # The configured URL is db_url; the engine behind the unit of work is a SQLite file.
        headers = auth(request.getfixturevalue("keys"), "admin")
        sqlite_url = os.environ["TASKQ_DB_URL"]
        real_create_engine = session_module.create_engine
        configured = []

        def bind_to_sqlite(url, **options):
            configured.append(make_url(url).password)
            return real_create_engine(sqlite_url, **options)

        monkeypatch.setattr(session_module, "create_engine", bind_to_sqlite)
    monkeypatch.setenv("TASKQ_DB_URL", db_url)

    async def scenario():
        async with serving() as client:
            return await client.request(*route.split(), headers=headers)

    response = asyncio.run(scenario())
    captured = capsys.readouterr()
    result_log_text = caplog.text + captured.out + captured.err

    if db_state == "up":
        assert configured == [db_password]
    assert response.status_code == int(expected_status)
    assert db_password not in result_log_text
    assert db_password not in response.text


@pytest.mark.parametrize("route,missing", [("/openapi.json", "0")])
def test_nfr05_openapi_every_endpoint_has_summary_and_description(database, route, missing):  # noqa: F811
    async def scenario():
        async with serving() as client:
            return await client.get(route)

    paths = asyncio.run(scenario()).json()["paths"]
    operations = [(method, path, operation) for path, item in paths.items()
                  for method, operation in item.items()]
    result_missing = [f"{method} {path}" for method, path, operation in operations
                      if not operation.get("summary") or not operation.get("description")]

    assert len(operations) >= 9
    assert len(result_missing) == int(missing), result_missing


@pytest.mark.parametrize("route,expected_status", [("/healthz", "200")])
def test_app_starts_and_health_endpoint_returns_200(database, route, expected_status):  # noqa: F811
    async def scenario():
        async with serving() as client:
            return await client.get(route)

    assert asyncio.run(scenario()).status_code == int(expected_status)


@pytest.mark.parametrize("task_command", ["echo wired"])
def test_e2e_api_to_database_and_runner_wired(keys, task_command):  # noqa: F811
    async def scenario():
        # `app` is the entry point that uvicorn serves.
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                task_id = await create(client, keys, command=task_command)
                accepted = await client.post(f"/v1/tasks/{task_id}/run",
                                             headers=auth(keys, "write"))
                status = await finished(client, keys, task_id)
                runs = await client.get(f"/v1/tasks/{task_id}/runs", headers=auth(keys, "read"))
                return task_id, accepted.json()["run_id"], status, runs.json()["items"]

    task_id, run_id, status, (run,) = asyncio.run(scenario())

    assert status == "done"
    assert (run["run_id"], run["exit_code"], run["stdout_tail"]) == (run_id, 0, "wired\n")
    assert run_sql("SELECT task_id FROM task_results WHERE id = :id", id=run_id) == [(task_id,)]
