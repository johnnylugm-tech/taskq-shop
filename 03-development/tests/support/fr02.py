"""Helpers of test_fr02.py."""

import asyncio
import time

import pytest
from sqlalchemy import select, text
from test_fr01 import AMPLE_TOKENS, Api, Database

from taskq_api.app import create_app
from taskq_api.repository.orm import Base

RUN_DEADLINE_S = 20.0


class RunDatabase(Database):
    """Adds the reads and the status recorder that the run tests need."""

    def rows(self, table_name, column_name, value):
        """Every matching row as a dict."""
        table = Base.metadata.tables[table_name]
        query = select(table).where(table.c[column_name] == value)
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(query).mappings()]

    def task_status(self, task_id):
        (row,) = self.rows("tasks", "id", task_id)
        return str(row["status"])

    def record_statuses(self):
        """Log each status a task takes; triggers cannot miss a short-lived one."""
        self.execute("CREATE TABLE status_log (n INTEGER PRIMARY KEY, task_id TEXT, status TEXT)")
        self.execute("CREATE TRIGGER log_insert AFTER INSERT ON tasks BEGIN "
                     "INSERT INTO status_log (task_id, status) VALUES (NEW.id, NEW.status); END")
        self.execute("CREATE TRIGGER log_update AFTER UPDATE ON tasks "
                     "WHEN NEW.status <> OLD.status BEGIN "
                     "INSERT INTO status_log (task_id, status) VALUES (NEW.id, NEW.status); END")

    def recorded_statuses(self, task_id):
        query = text("SELECT status FROM status_log WHERE task_id = :task_id ORDER BY n")
        with self.engine.connect() as connection:
            return list(connection.scalars(query, {"task_id": task_id}))


class RunApi(Api):
    """Client that can also start runs, race them and wait for their end."""

    def __init__(self, app, db):
        super().__init__(app)
        self.db = db

    def create_task(self, command):
        response = self.request("POST", "/v1/tasks", "write", json={"command": command})
        assert response.status_code == 201
        return response.json()["id"]

    def start_run(self, task_id, scope="write"):
        response = self.request("POST", f"/v1/tasks/{task_id}/run", scope)
        assert response.status_code == 202
        return response.json()["run_id"]

    def race_runs(self, task_id, callers):
        """Send all run requests at once and return their responses."""
        async def race():
            url = f"/v1/tasks/{task_id}/run"
            return await asyncio.gather(
                *(self._request("POST", url, "write", {}) for _ in range(callers)))

        return self.runner.run(race())

    def wait_for_result(self, run_id):
        """Let the runner work until the run's result row exists, then return the row."""
        deadline = time.monotonic() + RUN_DEADLINE_S
        while time.monotonic() < deadline:
            found = self.db.rows("task_results", "id", run_id)
            if found:
                return found[0]
            self.runner.run(asyncio.sleep(0.02))
        pytest.fail(f"run {run_id} stored no result within {RUN_DEADLINE_S} s")

    def wait_until(self, condition):
        """Let the runner work until the condition holds."""
        deadline = time.monotonic() + RUN_DEADLINE_S
        while not condition():
            assert time.monotonic() < deadline, "condition not reached in time"
            self.runner.run(asyncio.sleep(0.02))

    def run_to_end(self, command):
        """Create a task, run it and return (task_id, run_id, result row)."""
        task_id = self.create_task(command)
        run_id = self.start_run(task_id)
        return task_id, run_id, self.wait_for_result(run_id)


def fail_to_store(repository, result):
    """Stand-in for ResultRepository.add on a database that rejects the result."""
    raise RuntimeError("secret output")


@pytest.fixture
def db(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'taskq.db'}"
    monkeypatch.setenv("TASKQ_DB_URL", url)
    monkeypatch.setenv("TASKQ_RATE_BURST", str(AMPLE_TOKENS))
    # Tests that leave a run in flight must not wait for the default 30 s drain (FR-08).
    monkeypatch.setenv("TASKQ_DRAIN_TIMEOUT", "0.1")
    monkeypatch.delenv("TASKQ_TASK_TIMEOUT", raising=False)
    database = RunDatabase(url)
    for scope in ("read", "write", "admin"):
        database.add_key(scope)
    yield database
    database.engine.dispose()


@pytest.fixture
def launch(db):
    """Start the app on demand, after the test has prepared the environment."""
    clients = []

    def start():
        client = RunApi(create_app(), db)
        client.start()
        clients.append(client)
        return client

    yield start
    for client in clients:
        client.stop()


@pytest.fixture
def api(launch):
    return launch()
