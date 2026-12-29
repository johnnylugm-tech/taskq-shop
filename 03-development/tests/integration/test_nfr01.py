"""[NFR-01] Latency and SQL statement count over httpx.ASGITransport (TEST_SPEC.md NFR-01 1-3)."""

import asyncio
import math
import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, event, insert
from sqlalchemy.engine import Engine
from test_api_flows import auth, database, serving  # noqa: F401  (database is a fixture)

from taskq_api.__main__ import main
from taskq_api.repository.orm import TaskRow

EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def read_key(database, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv("TASKQ_RATE_BURST", "1000000")
    assert main(["key", "create", "--scope", "read"]) == 0
    return {"read": capsys.readouterr().out.strip()}


def add_tasks(number, first=0):
    rows = [{"id": str(uuid.uuid4()), "command": "echo seeded", "name": f"seeded-{index}",
             "status": "pending", "created_at": EPOCH + timedelta(seconds=index)}
            for index in range(first, first + number)]
    engine = create_engine(os.environ["TASKQ_DB_URL"])
    with engine.begin() as connection:
        connection.execute(insert(TaskRow.__table__), rows)
    engine.dispose()
    return [row["id"] for row in rows]


@contextmanager
def blocking_get(keys):
    """A synchronous GET for the benchmark; one task holds the app lifespan throughout."""
    with asyncio.Runner() as runner:
        started, stopping = asyncio.Event(), asyncio.Event()
        holder = {}

        async def own():
            async with serving() as client:
                holder["client"] = client
                started.set()
                await stopping.wait()

        async def start():
            task = asyncio.create_task(own())
            await started.wait()
            return task

        task = runner.run(start())

        async def get(url):
            return await holder["client"].get(url, headers=auth(keys, "read"))

        try:
            yield lambda url: runner.run(get(url))
        finally:
            async def stop():
                stopping.set()
                await task

            runner.run(stop())


def measure(benchmark, get, url, rounds):
    """Return the p95 in milliseconds and every response of the benchmarked rounds."""
    responses = []
    benchmark.pedantic(lambda: responses.append(get(url)), rounds=rounds, iterations=1)
    data = sorted(benchmark.stats.stats.data)
    return data[math.ceil(0.95 * len(data)) - 1] * 1000, responses


@pytest.mark.parametrize("rows,p95_budget_ms,rounds", [("10000", "30", "200")])
def test_nfr01_get_task_p95_under_30ms_with_10000_rows(
        benchmark, read_key, rows, p95_budget_ms, rounds):
    ids = add_tasks(int(rows))
    with blocking_get(read_key) as get:
        result_p95_ms, responses = measure(
            benchmark, get, f"/v1/tasks/{ids[len(ids) // 2]}", int(rounds))

    assert [r.status_code for r in responses] == [200] * int(rounds)
    assert result_p95_ms < float(p95_budget_ms)


@pytest.mark.parametrize("rows,limit,p95_budget_ms,rounds", [("10000", "50", "80", "100")])
def test_nfr01_list_tasks_limit_50_p95_under_80ms_with_10000_rows(
        benchmark, read_key, rows, limit, p95_budget_ms, rounds):
    add_tasks(int(rows))
    with blocking_get(read_key) as get:
        result_p95_ms, responses = measure(
            benchmark, get, f"/v1/tasks?limit={limit}", int(rounds))

    assert [r.status_code for r in responses] == [200] * int(rounds)
    assert all(len(r.json()["items"]) == 50 for r in responses)
    assert result_p95_ms < float(p95_budget_ms)


@pytest.mark.parametrize("small_rows,large_rows,limit", [("1", "50", "50")])
def test_nfr01_list_sql_statement_count_constant_across_row_counts(
        read_key, small_rows, large_rows, limit):
    statements = []

    def record(connection, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    def count(get, expected_items):
        statements.clear()
        event.listen(Engine, "before_cursor_execute", record)
        try:
            response = get(f"/v1/tasks?limit={limit}")
        finally:
            event.remove(Engine, "before_cursor_execute", record)
        assert len(response.json()["items"]) == expected_items
        return len(statements)

    add_tasks(int(small_rows))
    with blocking_get(read_key) as get:
        result_statements_small = count(get, int(small_rows))
        add_tasks(int(large_rows) - int(small_rows), first=int(small_rows))
        result_statements_large = count(get, int(large_rows))

    assert result_statements_small > 0
    assert result_statements_small == result_statements_large
