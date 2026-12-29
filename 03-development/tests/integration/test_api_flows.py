"""[NFR-10] End-to-end flows: the real app over httpx.ASGITransport on a migrated SQLite file.

The schema comes from the Alembic revisions and the keys from the command line, so nothing
is seeded behind the back of the product and no handler is called directly.

Citations: SPEC.md:259-263; SRS.md:309-314
"""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config

from taskq_api.__main__ import main
from taskq_api.app import create_app

ALEMBIC_INI = Path(__file__).resolve().parents[3] / "alembic.ini"
PROBLEM_JSON = "application/problem+json"
RUN_DEADLINE_S = 30


@pytest.fixture
def database(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TASKQ_DB_URL", f"sqlite:///{tmp_path / 'taskq.db'}")
    monkeypatch.setenv("TASKQ_RATE_BURST", "1000")
    assert main(["migrate"]) == 0
    capsys.readouterr()


@pytest.fixture
def keys(database, capsys):
    """One plaintext key per scope, as `key create` prints it."""
    created = {}
    for scope in ("read", "write", "admin"):
        assert main(["key", "create", "--scope", scope]) == 0
        created[scope] = capsys.readouterr().out.strip()
    return created


@asynccontextmanager
async def serving():
    app = create_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


def auth(keys, scope):
    return {"X-API-Key": keys[scope]}


async def create(client, keys, **body):
    response = await client.post("/v1/tasks", json=body, headers=auth(keys, "write"))
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def finished(client, keys, task_id):
    """Poll the task until its run is over and return the status."""
    async with asyncio.timeout(RUN_DEADLINE_S):
        while True:
            response = await client.get(f"/v1/tasks/{task_id}", headers=auth(keys, "read"))
            if response.json()["status"] not in ("pending", "running"):
                return response.json()["status"]
            await asyncio.sleep(0.02)


def assert_problem(response, status, type_uri):
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == PROBLEM_JSON
    assert response.json()["type"] == type_uri


def test_task_lifecycle_from_creation_to_deletion(keys):
    async def scenario():
        async with serving() as client:
            first = await create(client, keys, command="echo one", name="first")
            second = await create(client, keys, command="echo two")

            page = await client.get("/v1/tasks?limit=1", headers=auth(keys, "read"))
            assert [item["id"] for item in page.json()["items"]] == [second]
            cursor = page.json()["next_cursor"]
            page = await client.get(f"/v1/tasks?limit=1&cursor={cursor}",
                                    headers=auth(keys, "read"))
            assert [item["id"] for item in page.json()["items"]] == [first]

            accepted = await client.post(f"/v1/tasks/{first}/run", headers=auth(keys, "write"))
            assert accepted.status_code == 202
            assert await finished(client, keys, first) == "done"
            runs = await client.get(f"/v1/tasks/{first}/runs", headers=auth(keys, "read"))
            (run,) = runs.json()["items"]
            assert (run["exit_code"], run["stdout_tail"]) == (0, "one\n")

            metrics = await client.get("/v1/metrics", headers=auth(keys, "admin"))
            assert metrics.status_code == 200
            deleted = await client.delete(f"/v1/tasks/{first}", headers=auth(keys, "admin"))
            assert deleted.status_code == 204
            gone = await client.get(f"/v1/tasks/{first}", headers=auth(keys, "read"))
            assert_problem(gone, 404, "/errors/not-found")

    asyncio.run(scenario())


@pytest.mark.parametrize("task_command,timeout_s,expected_status", [
    ("false", "10", "failed"),
    ("sleep 30", "0.2", "timeout"),
    ("no-such-program", "10", "failed"),
])
def test_unsuccessful_run_is_recorded(keys, monkeypatch, task_command, timeout_s,
                                      expected_status):
    monkeypatch.setenv("TASKQ_TASK_TIMEOUT", timeout_s)

    async def scenario():
        async with serving() as client:
            task_id = await create(client, keys, command=task_command)
            await client.post(f"/v1/tasks/{task_id}/run", headers=auth(keys, "write"))
            assert await finished(client, keys, task_id) == expected_status

    asyncio.run(scenario())


def test_rejected_requests_answer_with_problem_documents(keys):
    async def scenario():
        async with serving() as client:
            assert_problem(await client.get("/v1/tasks"), 401, "/errors/unauthenticated")
            forbidden = await client.post("/v1/tasks", json={"command": "date"},
                                          headers=auth(keys, "read"))
            assert_problem(forbidden, 403, "/errors/forbidden")
            missing = await client.get("/v1/tasks/unknown", headers=auth(keys, "read"))
            assert_problem(missing, 404, "/errors/not-found")
            await create(client, keys, command="date", name="taken")
            duplicate = await client.post("/v1/tasks", headers=auth(keys, "write"),
                                          json={"command": "date", "name": "taken"})
            assert_problem(duplicate, 409, "/errors/conflict")
            injected = await client.post("/v1/tasks", headers=auth(keys, "write"),
                                         json={"command": "date; ls"})
            assert_problem(injected, 422, "/errors/validation")

    asyncio.run(scenario())


def test_rate_limit_triggers_and_recovers(keys, monkeypatch, capsys):
    monkeypatch.setenv("TASKQ_RATE_BURST", "2")
    monkeypatch.setenv("TASKQ_RATE_PER_SEC", "2")
    assert main(["key", "create", "--scope", "read"]) == 0
    limited = {"read": capsys.readouterr().out.strip()}

    async def scenario():
        async with serving() as client:
            for _ in range(2):
                allowed = await client.get("/v1/tasks", headers=auth(limited, "read"))
                assert allowed.status_code == 200
            rejected = await client.get("/v1/tasks", headers=auth(limited, "read"))
            assert_problem(rejected, 429, "/errors/rate-limited")
            await asyncio.sleep(int(rejected.headers["retry-after"]))
            recovered = await client.get("/v1/tasks", headers=auth(limited, "read"))
            assert recovered.status_code == 200

    asyncio.run(scenario())


def test_migration_round_trip_moves_readiness_and_keeps_tasks(keys):
    config = Config(str(ALEMBIC_INI))

    async def ready_status():
        async with serving() as client:
            return (await client.get("/readyz")).status_code

    async def add_task():
        async with serving() as client:
            return await create(client, keys, command="date", name="survivor")

    async def read_task(task_id):
        async with serving() as client:
            return (await client.get(f"/v1/tasks/{task_id}", headers=auth(keys, "read"))).json()

    task_id = asyncio.run(add_task())
    command.downgrade(config, "-1")
    assert asyncio.run(ready_status()) == 503
    assert main(["healthcheck"]) == 1
    command.upgrade(config, "head")
    assert asyncio.run(ready_status()) == 200
    assert main(["healthcheck"]) == 0
    assert asyncio.run(read_task(task_id))["name"] == "survivor"


def test_shutdown_drains_the_run_in_flight(keys):
    async def scenario():
        async with serving() as client:
            task_id = await create(client, keys, command="sleep 0.5")
            await client.post(f"/v1/tasks/{task_id}/run", headers=auth(keys, "write"))
        async with serving() as client:
            response = await client.get(f"/v1/tasks/{task_id}", headers=auth(keys, "read"))
            assert response.json()["status"] == "done"

    asyncio.run(scenario())


def test_seed_command_adds_tasks_that_the_api_lists(keys):
    assert main(["seed"]) == 0

    async def scenario():
        async with serving() as client:
            listed = await client.get("/v1/tasks", headers=auth(keys, "read"))
            assert len(listed.json()["items"]) == 3

    asyncio.run(scenario())
