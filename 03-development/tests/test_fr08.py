"""[FR-08] Failing tests for the asynchronous runner (TEST_SPEC.md, FR-08 cases 1-9).

The app runs in-process with its lifespan entered (helpers shared with test_fr01 and test_fr02);
only the task commands are child processes, and they are always real ones. Leaving the lifespan
is the service shutdown. Nothing is mocked: the recorders below still do the real work.

Names the specification leaves open, fixed here for the GREEN step:
# GREEN TODO: taskq_api.config.Settings must have max_concurrent: int (TASKQ_MAX_CONCURRENT)
#   and drain_timeout: float (TASKQ_DRAIN_TIMEOUT).
# GREEN TODO: the runner must open its group as asyncio.TaskGroup() and create one task per
#   worker in it; the workers themselves call run_command (SAD 3.5).
# GREEN TODO: leaving the app lifespan drains the runner. A lifespan that is cancelled instead
#   also marks its runs interrupted, then lets the CancelledError through (SAD 3.5).
"""

import asyncio
import os
import shlex
import subprocess
import sys
import time

import pytest
from test_fr01 import AMPLE_TOKENS
from test_fr02 import RunApi, RunDatabase

from taskq_api.app import create_app
from taskq_api.config import load_settings
from taskq_api.service.runner.process import run_command

START_DEADLINE_S = 10.0
SHUTDOWN_MARGIN_S = 5.0  # for a shutdown or a timeout; far below the 30 s that the long commands would take


# --- helpers ----------------------------------------------------------------

def _exists(pid):
    """True while the pid is in the process table; an unreaped zombie still is."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _alive_after_grace(pids, grace_s=2.0):
    """The pids that stay alive; init may need a moment to reap a killed orphan."""
    deadline = time.monotonic() + grace_s
    alive = [pid for pid in pids if _exists(pid)]
    while alive and time.monotonic() < deadline:
        time.sleep(0.02)
        alive = [pid for pid in alive if _exists(pid)]
    return alive


def _child_pids(parent_pid):
    listed = subprocess.run(["pgrep", "-P", str(parent_pid)], capture_output=True, text=True,
                            check=False)
    return [int(pid) for pid in listed.stdout.split()]


class ChildRecorder:
    """Starts the real children and remembers them, their peak number and their starters."""

    def __init__(self, real_exec):
        self._real_exec = real_exec
        self._starting = 0
        self.processes = []
        self.starters = []
        self.peak_running = 0

    async def __call__(self, *argv, **kwargs):
        self.starters.append(asyncio.current_task())
        self._starting += 1
        running = sum(process.returncode is None for process in self.processes)
        self.peak_running = max(self.peak_running, running + self._starting)
        try:
            process = await self._real_exec(*argv, **kwargs)
            self.processes.append(process)
        finally:
            self._starting -= 1
        return process


class RunnerApi(RunApi):
    """Client whose app can be shut down, or cancelled, in the middle of a test."""

    running = False

    def start(self):
        super().start()
        self.running = True

    def stop(self):
        """Shut the service down; does nothing the second time."""
        if self.running:
            self.running = False
            super().stop()

    def cancel(self):
        """Cancel the lifespan and return the name of the exception that comes out of it."""
        self.running = False
        try:
            return self.runner.run(self._cancel())
        finally:
            self.runner.close()

    async def _cancel(self):
        self.lifespan.cancel()
        (outcome,) = await asyncio.gather(self.lifespan, return_exceptions=True)
        return type(outcome).__name__

    def wait_until(self, condition):
        """Let the event loop work until the condition holds."""
        deadline = time.monotonic() + START_DEADLINE_S
        while not condition():
            assert time.monotonic() < deadline, "the expected state was not reached"
            self.runner.run(asyncio.sleep(0.01))


@pytest.fixture
def db(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'taskq.db'}"
    monkeypatch.setenv("TASKQ_DB_URL", url)
    monkeypatch.setenv("TASKQ_RATE_BURST", str(AMPLE_TOKENS))
    # Long enough that only the shutdown can end a "sleep 30".
    monkeypatch.setenv("TASKQ_TASK_TIMEOUT", "60")
    monkeypatch.setenv("TASKQ_DRAIN_TIMEOUT", "0.1")
    monkeypatch.delenv("TASKQ_MAX_CONCURRENT", raising=False)
    database = RunDatabase(url)
    for scope in ("read", "write", "admin"):
        database.add_key(scope)
    yield database
    database.engine.dispose()


@pytest.fixture
def children(monkeypatch):
    recorder = ChildRecorder(asyncio.create_subprocess_exec)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", recorder)
    return recorder


@pytest.fixture
def launch(db, children):
    """Start the app on demand, after the test has prepared the environment."""
    clients = []

    def start():
        client = RunnerApi(create_app(), db)
        client.start()
        clients.append(client)
        return client

    yield start
    for client in clients:
        client.stop()


# --- task group -------------------------------------------------------------

@pytest.mark.parametrize("workers", ["2"])
def test_fr08_background_runs_managed_by_taskgroup(db, launch, children, monkeypatch, workers):
    groups = []

    class RecordingTaskGroup(asyncio.TaskGroup):
        def __init__(self):
            super().__init__()
            self.created = []
            groups.append(self)

        def create_task(self, *args, **kwargs):
            created = super().create_task(*args, **kwargs)
            self.created.append(created)
            return created

    monkeypatch.setattr(asyncio, "TaskGroup", RecordingTaskGroup)
    monkeypatch.setenv("TASKQ_MAX_CONCURRENT", workers)
    api = launch()
    # More runs than workers: a group that gets one task per run would grow past the limit.
    run_ids = [api.start_run(db.add_task(command="true")) for _ in range(int(workers) + 2)]
    for run_id in run_ids:
        api.wait_for_result(run_id)
    result_taskgroup_count = len(groups)
    assert result_taskgroup_count == 1
    result_worker_tasks = len(groups[0].created)
    assert result_worker_tasks == int(workers)
    assert len(children.starters) == len(run_ids)
    assert set(children.starters) <= set(groups[0].created)
    api.stop()
    assert all(worker.done() for worker in groups[0].created)


# --- graceful drain ---------------------------------------------------------

@pytest.mark.parametrize("drain_timeout_s", ["10.0"])
@pytest.mark.parametrize("command", ["sleep 1"])
def test_fr08_shutdown_drains_in_flight_tasks(
        db, launch, children, monkeypatch, command, drain_timeout_s):
    monkeypatch.setenv("TASKQ_DRAIN_TIMEOUT", drain_timeout_s)
    api = launch()
    task_id = db.add_task(command=command)
    run_id = api.start_run(task_id)
    api.wait_until(lambda: children.processes)
    assert db.task_status(task_id) == "running"
    stopping = time.monotonic()
    api.stop()
    elapsed_s = time.monotonic() - stopping
    result_task_status = db.task_status(task_id)
    assert result_task_status == "done"
    (stored,) = db.rows("task_results", "task_id", task_id)
    assert (stored["id"], stored["exit_code"]) == (run_id, 0)
    # The drain ends with the last run, not with the timeout.
    assert elapsed_s < float(drain_timeout_s) / 2


@pytest.mark.parametrize("drain_timeout_s", ["0.5"])
@pytest.mark.parametrize("command", ["sleep 30"])
def test_fr08_drain_timeout_marks_task_interrupted(
        db, launch, children, monkeypatch, command, drain_timeout_s):
    monkeypatch.setenv("TASKQ_DRAIN_TIMEOUT", drain_timeout_s)
    api = launch()
    task_id = db.add_task(command=command)
    api.start_run(task_id)
    api.wait_until(lambda: children.processes)
    stopping = time.monotonic()
    api.stop()
    elapsed_s = time.monotonic() - stopping
    result_task_status = db.task_status(task_id)
    assert result_task_status == "interrupted"
    (child,) = children.processes
    result_child_alive = _exists(child.pid)
    assert result_child_alive == False  # noqa: E712 - TEST_SPEC predicate FR-08-S05
    assert float(drain_timeout_s) <= elapsed_s < SHUTDOWN_MARGIN_S


@pytest.mark.parametrize("env_value", [""])
def test_fr08_drain_timeout_config_default_30(monkeypatch, env_value):
    # SPEC_AMBIGUITY: env_value="" is read as "variable not set", the case of the default.
    assert env_value == ""
    monkeypatch.delenv("TASKQ_DRAIN_TIMEOUT", raising=False)
    result_drain_timeout = load_settings().drain_timeout
    assert result_drain_timeout == 30.0
    assert isinstance(result_drain_timeout, float)


@pytest.mark.parametrize("drain_timeout_s", ["0.5"])
@pytest.mark.parametrize("command", ["sleep 30"])
@pytest.mark.parametrize("submitted", ["3"])
@pytest.mark.parametrize("max_concurrent", ["1"])
def test_fr08_shutdown_marks_queued_runs_interrupted(
        db, launch, children, monkeypatch, max_concurrent, submitted, command, drain_timeout_s):
    monkeypatch.setenv("TASKQ_MAX_CONCURRENT", max_concurrent)
    monkeypatch.setenv("TASKQ_DRAIN_TIMEOUT", drain_timeout_s)
    api = launch()
    task_ids = [db.add_task(command=command) for _ in range(int(submitted))]
    for task_id in task_ids:
        api.start_run(task_id)
    api.wait_until(lambda: children.processes)
    stopping = time.monotonic()
    api.stop()
    elapsed_s = time.monotonic() - stopping
    result_interrupted_count = [db.task_status(task_id) for task_id in task_ids].count(
        "interrupted")
    assert result_interrupted_count == int(submitted)
    # The queued runs never started, not even while the running one was being cancelled.
    assert len(children.processes) == int(max_concurrent)
    assert not any(_exists(process.pid) for process in children.processes)
    assert elapsed_s < SHUTDOWN_MARGIN_S


# --- concurrency limit ------------------------------------------------------

@pytest.mark.parametrize("command", ["sleep 0.3"])
@pytest.mark.parametrize("submitted", ["6"])
@pytest.mark.parametrize("max_concurrent", ["2"])
def test_fr08_concurrency_capped_and_excess_runs_queue(
        db, launch, children, monkeypatch, max_concurrent, submitted, command):
    monkeypatch.setenv("TASKQ_MAX_CONCURRENT", max_concurrent)
    api = launch()
    task_ids = [db.add_task(command=command) for _ in range(int(submitted))]
    run_ids = [api.start_run(task_id) for task_id in task_ids]
    for run_id in run_ids:
        api.wait_for_result(run_id)
    result_peak_running = children.peak_running
    assert result_peak_running == int(max_concurrent)
    result_done_count = [db.task_status(task_id) for task_id in task_ids].count("done")
    assert result_done_count == int(submitted)
    assert len(children.processes) == int(submitted)


@pytest.mark.parametrize("env_value", [""])
def test_fr08_max_concurrent_config_default_8(monkeypatch, env_value):
    # SPEC_AMBIGUITY: env_value="" is read as "variable not set", the case of the default.
    assert env_value == ""
    monkeypatch.delenv("TASKQ_MAX_CONCURRENT", raising=False)
    result_max_concurrent = load_settings().max_concurrent
    assert result_max_concurrent == 8
    assert isinstance(result_max_concurrent, int)


# --- timeout and cancellation -----------------------------------------------

@pytest.mark.parametrize("timeout_s", ["0.5"])
@pytest.mark.parametrize("command", ["sh -c 'sleep 30 & wait'"])
def test_fr08_timeout_kills_and_reaps_subprocess_leaving_no_orphan(
        children, monkeypatch, command, timeout_s):
    # SPEC.md:149 names the mechanism; the outcome alone would not tell it from another one.
    real_wait_for = asyncio.wait_for
    waited_timeouts = []

    async def recording_wait_for(awaitable, timeout):
        waited_timeouts.append(timeout)
        return await real_wait_for(awaitable, timeout)

    monkeypatch.setattr(asyncio, "wait_for", recording_wait_for)

    async def run_and_find_grandchild():
        run = asyncio.create_task(run_command(command, float(timeout_s)))
        grandchildren = []
        while not grandchildren and not run.done():
            await asyncio.sleep(0.02)
            if children.processes:
                grandchildren = _child_pids(children.processes[0].pid)
        outcome = await run
        # Checked before the loop closes: the child is reaped when run_command returns.
        return outcome, grandchildren, _exists(children.processes[0].pid)

    started = time.monotonic()
    outcome, grandchildren, child_unreaped = asyncio.run(run_and_find_grandchild())
    # Otherwise an orphan that merely ran to its own end would look like a killed one.
    assert time.monotonic() - started < SHUTDOWN_MARGIN_S
    assert len(grandchildren) == 1, "the background sleep was not seen running"
    (child,) = children.processes
    assert not child_unreaped
    result_alive_pids = _alive_after_grace([child.pid, *grandchildren])
    assert result_alive_pids == []
    result_returncode = child.returncode
    assert result_returncode != None  # noqa: E711 - TEST_SPEC predicate FR-08-S11
    assert outcome.exit_code is None
    assert waited_timeouts == [float(timeout_s)]


@pytest.mark.parametrize("cancel_after_s", ["0.2"])
@pytest.mark.parametrize("command", ["sleep 30"])
def test_fr08_cancelled_error_propagates_from_runner(
        db, launch, children, command, cancel_after_s):
    # First run_command alone, then the whole runner with a run in flight.
    async def cancel_run_command():
        run = asyncio.create_task(run_command(command, 60.0))
        await asyncio.sleep(float(cancel_after_s))
        run.cancel()
        (outcome,) = await asyncio.gather(run, return_exceptions=True)
        return type(outcome).__name__

    result_raised = asyncio.run(cancel_run_command())
    assert result_raised == "CancelledError"
    result_child_alive = _exists(children.processes[0].pid)
    assert result_child_alive == False  # noqa: E712 - TEST_SPEC predicate FR-08-S05

    api = launch()
    task_id = db.add_task(command=command)
    api.start_run(task_id)
    api.wait_until(lambda: len(children.processes) == 2)
    result_raised = api.cancel()
    assert result_raised == "CancelledError"
    result_child_alive = _exists(children.processes[1].pid)
    assert result_child_alive == False  # noqa: E712 - TEST_SPEC predicate FR-08-S05
    assert db.task_status(task_id) == "interrupted"


# --- failures and edge cases of the runner modules --------------------------

def test_fr08_worker_survives_run_that_cannot_be_recorded(db, launch, monkeypatch, caplog):
    monkeypatch.setenv("TASKQ_MAX_CONCURRENT", "1")  # the next run needs the same worker
    db.execute("CREATE TRIGGER injected_fault BEFORE INSERT ON task_results "
               "BEGIN SELECT RAISE(ABORT, 'injected fault'); END")
    api = launch()
    broken_task = db.add_task(command="echo private-output")
    broken_run = api.start_run(broken_task)

    def reports():
        return [record.getMessage() for record in caplog.records
                if record.name == "taskq_api.service.runner"]

    api.wait_until(reports)
    (report,) = reports()
    assert broken_run in report
    # Database errors quote the statement and its values; none of that may be logged.
    assert "private-output" not in caplog.text
    assert "injected fault" not in caplog.text

    db.execute("DROP TRIGGER injected_fault")
    next_task = db.add_task(command="true")
    api.wait_for_result(api.start_run(next_task))
    assert db.task_status(next_task) == "done"
    api.stop()
    assert db.count("task_results", "task_id", broken_task) == 0
    assert db.task_status(broken_task) == "interrupted"


def test_fr08_timed_out_run_marks_task_timeout(db, launch, monkeypatch):
    monkeypatch.setenv("TASKQ_TASK_TIMEOUT", "0.2")
    api = launch()
    task_id = db.add_task(command="sleep 30")
    stored = api.wait_for_result(api.start_run(task_id))
    assert stored["exit_code"] is None
    assert db.task_status(task_id) == "timeout"


def test_fr08_second_run_of_running_task_is_rejected(db, launch, children):
    api = launch()
    task_id = db.add_task(command="sleep 30")
    api.start_run(task_id)
    response = api.request("POST", f"/v1/tasks/{task_id}/run", "write")
    assert response.status_code == 409
    api.wait_until(lambda: children.processes)
    assert len(children.processes) == 1


def test_fr08_finished_run_is_listed(db, launch):
    api = launch()
    task_id = db.add_task(command="echo hi")
    run_id = api.start_run(task_id)
    api.wait_for_result(run_id)
    response = api.request("GET", f"/v1/tasks/{task_id}/runs")
    assert response.status_code == 200
    (item,) = response.json()["items"]
    assert (item["run_id"], item["exit_code"], item["stdout_tail"]) == (run_id, 0, "hi\n")


def test_fr08_command_that_cannot_start_is_a_failed_run():
    # Not parametrized: the mirror check rejects rows that TEST_SPEC does not declare.
    for command in ("echo 'unbalanced", "/nonexistent/program"):
        outcome = asyncio.run(run_command(command, 10.0))
        assert outcome.exit_code == 127
        assert outcome.stdout_tail == ""
        assert outcome.stderr_tail == "The command could not be started."


def test_fr08_overlong_output_line_is_redacted():
    script = "print('x' * 70000); print('end')"
    outcome = asyncio.run(run_command(shlex.join([sys.executable, "-c", script]), 10.0))
    assert outcome.exit_code == 0
    assert outcome.stdout_tail == "[REDACTED]\nend\n"
