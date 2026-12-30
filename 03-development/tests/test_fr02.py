"""[FR-02] Tests for the task execution endpoints (TEST_SPEC.md, FR-02 cases 1-24).

The app runs in-process with its lifespan entered (helpers shared with test_fr01); only
the task command is a child process, and it is always a real one. The event loop, and so
the runner, advances only inside RunApi calls. Tests wait on the database, not the API.

The scope clauses of SPEC.md:95 and :99 are not asserted here: enforcement belongs to FR-04,
and TEST_SPEC.md verifies it in test_fr04_each_endpoint_enforces_its_required_scope (14-15).
"""

import asyncio
import logging
import os
import shlex
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session
from test_fr01 import EPOCH, PROBLEM_JSON

from taskq_api.app import create_app
from taskq_api.config import load_settings
from taskq_api.repository.results import ResultRepository
from taskq_api.repository.session import open_unit_of_work
from taskq_api.repository.tasks import TaskRepository
from taskq_api.service.runner import Runner
from taskq_api.service.runner.process import run_command
from support.fr02 import (  # noqa: F401  (fixtures and re-exports)
    RunApi,
    RunDatabase,
    api as api,
    db as db,
    fail_to_store,
    launch as launch,
)

RESULT_COLUMNS = ("exit_code", "stdout_tail", "stderr_tail", "duration_ms", "finished_at")


# --- start a run ------------------------------------------------------------

@pytest.mark.parametrize("scope,command,expected_status", [("write", "echo hi", "202")])
def test_fr02_run_returns_202_with_run_id(api, db, scope, command, expected_status):
    task_id = db.add_task(command=command)
    response = api.request("POST", f"/v1/tasks/{task_id}/run", scope)
    result_status = response.status_code
    assert result_status == int(expected_status)
    result_run_id = response.json()["run_id"]
    assert len(result_run_id) == 36
    assert str(uuid.UUID(result_run_id)) == result_run_id
    assert api.wait_for_result(result_run_id)["task_id"] == task_id


@pytest.mark.parametrize("start_status,expected_status", [
    ("pending", "202"), ("done", "202"), ("failed", "202"), ("timeout", "202"),
    ("interrupted", "202"),
])
def test_fr02_rerun_accepted_from_any_non_running_status(api, db, start_status, expected_status):
    task_id = db.add_task(status=start_status, command="echo hi")
    earlier_runs = 0 if start_status == "pending" else 1
    db.add_results(task_id, earlier_runs)
    response = api.request("POST", f"/v1/tasks/{task_id}/run", "write")
    result_status = response.status_code
    assert result_status == int(expected_status)
    api.wait_for_result(response.json()["run_id"])
    assert db.task_status(task_id) == "done"
    assert db.count("task_results", "task_id", task_id) == earlier_runs + 1


@pytest.mark.parametrize("start_status,expected_status", [("running", "409")])
def test_fr02_run_on_running_task_returns_409(api, db, start_status, expected_status):
    task_id = db.add_task(status=start_status)
    response = api.request("POST", f"/v1/tasks/{task_id}/run", "write")
    result_status = response.status_code
    assert result_status == int(expected_status)
    assert response.headers["content-type"] == PROBLEM_JSON
    result_problem_type = response.json()["type"]
    assert result_problem_type == "/errors/conflict"
    assert db.task_status(task_id) == start_status


@pytest.mark.parametrize("callers,command,start_status", [("10", "sleep 5", "pending")])
def test_fr02_run_state_transition_under_concurrent_load(
        api, db, callers, command, start_status):
    task_id = db.add_task(status=start_status, command=command)
    result_statuses = [reply.status_code for reply in api.race_runs(task_id, int(callers))]
    result_accepted_count = result_statuses.count(202)
    result_conflict_count = result_statuses.count(409)
    assert result_accepted_count == 1
    assert result_conflict_count == int(callers) - 1
    assert db.task_status(task_id) == "running"


@pytest.mark.parametrize("route,scope,task_id,expected_status", [
    ("POST /v1/tasks/{id}/run", "write", "00000000-0000-0000-0000-000000000000", "404"),
    ("GET /v1/tasks/{id}/runs", "read", "00000000-0000-0000-0000-000000000000", "404"),
])
def test_fr02_unknown_task_id_returns_404_problem_json(
        api, route, scope, task_id, expected_status):
    method, url = route.split(" ")
    response = api.request(method, url.replace("{id}", task_id), scope)
    result_status = response.status_code
    assert result_status == int(expected_status)
    assert response.headers["content-type"] == PROBLEM_JSON
    result_problem_type = response.json()["type"]
    assert result_problem_type == "/errors/not-found"


# --- subprocess -------------------------------------------------------------

# GREEN TODO: process.py must call it as asyncio.create_subprocess_exec(...), so that the
#   recording wrapper below, which still starts the real child, sees the call.
@pytest.mark.parametrize("subprocess_mode", ["in_process"])
def test_fr02_runner_uses_create_subprocess_exec_with_shlex_split(monkeypatch, subprocess_mode):
    command = "printf '%s' 'a b'"
    exec_calls, shell_flags = [], []
    real_exec, real_popen_init = asyncio.create_subprocess_exec, subprocess.Popen.__init__

    async def recording_exec(*argv, **kwargs):
        exec_calls.append(list(argv))
        return await real_exec(*argv, **kwargs)

    def recording_popen_init(self, *args, **kwargs):
        shell_flags.append(bool(kwargs.get("shell", False)))
        real_popen_init(self, *args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", recording_exec)
    monkeypatch.setattr(subprocess.Popen, "__init__", recording_popen_init)
    outcome = asyncio.run(run_command(command, 10.0))
    assert len(exec_calls) == 1
    result_argv = exec_calls[0]
    assert result_argv == ["printf", "%s", "a b"]
    assert len(shell_flags) == 1
    result_shell_used = any(shell_flags)
    assert result_shell_used == False  # noqa: E712 - TEST_SPEC predicate FR-02-S07
    assert (outcome.exit_code, outcome.stdout_tail, outcome.stderr_tail) == (0, "a b", "")


@pytest.mark.parametrize("command,leaked_prefix,leaked_canary,control_name,canary_value",
                         [("env", "TASKQ_", "TASKQ_CANARY", "CONTROL_CANARY", "canary-7f3a")])
def test_sec_t06_subprocess_env_excludes_taskq_variables(
        db, launch, monkeypatch, command, leaked_prefix, leaked_canary, control_name,
        canary_value):
    for variable in set(os.environ) - {"PATH", "TASKQ_DB_URL"}:
        monkeypatch.delenv(variable)
    monkeypatch.setenv(leaked_canary, canary_value)
    monkeypatch.setenv(control_name, canary_value)
    task_id, _, stored = launch().run_to_end(command)
    result_task_status, result_stdout_tail = db.task_status(task_id), stored["stdout_tail"]
    assert result_task_status == "done"
    assert control_name in result_stdout_tail
    assert f"{control_name}={canary_value}" in result_stdout_tail.splitlines()
    assert leaked_canary not in result_stdout_tail
    assert leaked_prefix not in result_stdout_tail


# --- timeout ----------------------------------------------------------------

@pytest.mark.parametrize("env_value,expected_timeout", [("", "10.0"), ("2.5", "2.5")])
def test_fr02_task_timeout_config_default_and_env_override(
        monkeypatch, env_value, expected_timeout):
    # SPEC_AMBIGUITY: env_value="" is read as "variable not set", the case of the default.
    monkeypatch.delenv("TASKQ_TASK_TIMEOUT", raising=False)
    if env_value:
        monkeypatch.setenv("TASKQ_TASK_TIMEOUT", env_value)
    result_timeout = load_settings().task_timeout
    assert result_timeout == float(expected_timeout)
    assert isinstance(result_timeout, float)


@pytest.mark.parametrize("env_var,timeout_s,command",
                         [("TASKQ_TASK_TIMEOUT", "0.5", "sleep 30")])
def test_fr02_runner_applies_configured_task_timeout(
        db, launch, monkeypatch, env_var, timeout_s, command):
    monkeypatch.setenv(env_var, timeout_s)
    api = launch()
    task_id = api.create_task(command)
    started = time.monotonic()
    stored = api.wait_for_result(api.start_run(task_id))
    result_elapsed_s = time.monotonic() - started
    # The stored duration is the run's own: milliseconds, spanning the deadline it hit.
    assert float(timeout_s) * 1000 <= stored["duration_ms"] <= result_elapsed_s * 1000
    result_task_status = db.task_status(task_id)
    assert result_task_status == "timeout"
    assert result_elapsed_s < 5
    assert result_elapsed_s >= float(timeout_s)


# --- state machine ----------------------------------------------------------

@pytest.mark.parametrize("subprocess_mode", ["in_process"])
def test_fr02_state_pending_running_done_on_exit_zero(api, db, subprocess_mode):
    command = "true"
    db.record_statuses()
    task_id, _, stored = api.run_to_end(command)
    result_state_sequence = db.recorded_statuses(task_id)
    assert result_state_sequence == ["pending", "running", "done"]
    result_exit_code = stored["exit_code"]
    assert result_exit_code == 0


@pytest.mark.parametrize("subprocess_mode", ["in_process"])
def test_fr02_state_failed_on_nonzero_exit(api, db, subprocess_mode):
    command = "false"
    db.record_statuses()
    task_id, _, stored = api.run_to_end(command)
    result_task_status, result_exit_code = db.task_status(task_id), stored["exit_code"]
    assert result_task_status == "failed"
    assert result_exit_code != 0
    assert result_exit_code == 1
    assert db.recorded_statuses(task_id) == ["pending", "running", "failed"]


# Not a TEST_SPEC case, so no parametrize row (the mirror check would reject it).
def test_fr02_command_that_cannot_start_is_a_failed_run(api, db):
    db.record_statuses()
    # An unknown program (OSError) and an unparsable command (ValueError).
    for command in ("taskq-no-such-program", "echo 'unbalanced"):
        task_id, _, stored = api.run_to_end(command)
        assert db.recorded_statuses(task_id) == ["pending", "running", "failed"]
        assert stored["exit_code"] == 127
        assert stored["stdout_tail"] == ""
        assert stored["stderr_tail"] == "The command could not be started."


@pytest.mark.parametrize("command,timeout_s", [("sleep 30", "0.5")])
def test_fr02_state_timeout_on_deadline_exceeded(db, launch, monkeypatch, command, timeout_s):
    monkeypatch.setenv("TASKQ_TASK_TIMEOUT", timeout_s)
    db.record_statuses()
    task_id, _, _ = launch().run_to_end(command)
    result_task_status = db.task_status(task_id)
    assert result_task_status == "timeout"
    assert db.recorded_statuses(task_id) == ["pending", "running", "timeout"]


@pytest.mark.parametrize("command,timeout_s,expected_status", [("sleep 30", "0.5", "200")])
def test_fr02_timed_out_task_reads_as_200_with_status_timeout(
        launch, monkeypatch, command, timeout_s, expected_status):
    monkeypatch.setenv("TASKQ_TASK_TIMEOUT", timeout_s)
    api = launch()
    task_id, _, _ = api.run_to_end(command)
    response = api.request("GET", f"/v1/tasks/{task_id}")
    result_status = response.status_code
    assert result_status == int(expected_status)
    result_task_status = response.json()["status"]
    assert result_task_status == "timeout"


# --- results ----------------------------------------------------------------

@pytest.mark.parametrize("subprocess_mode", ["in_process"])
def test_fr02_run_result_persisted_with_all_result_columns(api, db, subprocess_mode):
    command = "echo hi"
    before = datetime.now(timezone.utc)
    task_id, run_id, _ = api.run_to_end(command)
    (stored,) = db.rows("task_results", "task_id", task_id)
    assert stored["id"] == run_id
    (result_exit_code, result_stdout_tail, result_stderr_tail, result_duration_ms,
     result_finished_at) = (stored[column] for column in RESULT_COLUMNS)
    assert result_exit_code == 0
    assert "hi" in result_stdout_tail
    assert result_stderr_tail == ""
    assert result_duration_ms >= 0
    assert result_finished_at != None  # noqa: E711 - TEST_SPEC predicate FR-02-S18
    assert before <= result_finished_at <= datetime.now(timezone.utc)


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
@pytest.mark.parametrize("emitted_chars,kept_chars", [("2500", "2000")])
def test_fr02_output_tails_keep_last_2000_characters(api, db, stream, emitted_chars, kept_chars):
    # Numbered lines of 10 characters and 11 bytes: a tail cut by bytes is too short.
    line_count = int(emitted_chars) // 10
    result_emitted = "".join(f"l\u00edne-{n:04d}\n" for n in range(line_count))
    assert len(result_emitted) == int(emitted_chars)
    script = ("import sys\n"
              f"lines = [f'l{{chr(237)}}ne-{{n:04d}}' + chr(10) for n in range({line_count})]\n"
              f"sys.{stream}.buffer.write(''.join(lines).encode('utf-8'))")
    task_id, _, stored = api.run_to_end(shlex.join([sys.executable, "-c", script]))
    assert db.task_status(task_id) == "done"
    if stream == "stdout":
        result_stdout_tail = stored["stdout_tail"]
        assert len(result_stdout_tail) == 2000
        assert result_stdout_tail == result_emitted[-2000:]
        assert stored["stderr_tail"] == ""
    if stream == "stderr":
        result_stderr_tail = stored["stderr_tail"]
        assert len(result_stderr_tail) == 2000
        assert result_stderr_tail == result_emitted[-2000:]
        assert stored["stdout_tail"] == ""
    assert int(kept_chars) == 2000


@pytest.mark.parametrize("emitted_line_chars,filler_char,newline_count", [("1000000", "a", "0")])
def test_fr02_overlong_output_line_becomes_redacted(
        api, db, emitted_line_chars, filler_char, newline_count):
    script = (f"import sys\nsys.stdout.write('{filler_char}' * {emitted_line_chars}"
              f" + chr(10) * {newline_count})")
    task_id, _, stored = api.run_to_end(shlex.join([sys.executable, "-c", script]))
    result_task_status, result_stdout_tail = db.task_status(task_id), stored["stdout_tail"]
    assert result_task_status == "done"
    assert result_stdout_tail.strip() == "[REDACTED]"


@pytest.mark.parametrize("scope,seeded_runs,expected_status", [("read", "3", "200")])
def test_fr02_list_runs_returns_history_newest_first(
        api, db, scope, seeded_runs, expected_status):
    task_id, other_id = db.add_task(status="done"), db.add_task(status="done")
    db.add_results(other_id, 1)
    # Insertion order (1, 2, 0) differs from both age orders.
    for n in range(int(seeded_runs)):
        age = (n + 1) % int(seeded_runs)
        db.insert("task_results", id=str(uuid.uuid4()), task_id=task_id, exit_code=age,
                  stdout_tail=f"out-{age}", stderr_tail=f"err-{age}", duration_ms=age,
                  finished_at=EPOCH - timedelta(seconds=age))
    response = api.request("GET", f"/v1/tasks/{task_id}/runs", scope)
    result_status = response.status_code
    assert result_status == int(expected_status)
    result_runs = response.json()["items"]
    assert len(result_runs) == 3
    result_finished_at_order = [datetime.fromisoformat(run["finished_at"]) for run in result_runs]
    result_finished_at_newest_first = [
        EPOCH - timedelta(seconds=age) for age in range(int(seeded_runs))]
    assert result_finished_at_order == result_finished_at_newest_first
    seeded_ids = {row["id"] for row in db.rows("task_results", "task_id", task_id)}
    assert {run["run_id"] for run in result_runs} == seeded_ids
    newest_first = [(run["exit_code"], run["stdout_tail"], run["stderr_tail"],
                     run["duration_ms"]) for run in result_runs]
    assert newest_first == [(age, f"out-{age}", f"err-{age}", age)
                            for age in range(int(seeded_runs))]


# --- runner failure paths ---------------------------------------------------
# Not TEST_SPEC cases, so no parametrize rows.

def test_fr02_run_that_cannot_be_recorded_is_marked_interrupted(api, db, monkeypatch, caplog):
    monkeypatch.setattr(ResultRepository, "add", fail_to_store)
    task_id = api.create_task("echo hi")
    run_id = api.start_run(task_id)
    api.wait_until(lambda: db.task_status(task_id) == "interrupted")
    assert db.count("task_results", "task_id", task_id) == 0
    assert f"Run {run_id} was not completed: RuntimeError" in caplog.messages
    assert "secret output" not in caplog.text


def test_fr02_run_that_cannot_be_reconciled_is_marked_at_shutdown(db, monkeypatch, caplog):
    real_set_status, refused = TaskRepository.set_status, []

    def refuse_first_interrupted(self, task_id, status):
        if status == "interrupted" and not refused:
            refused.append(task_id)
            raise OSError("database unavailable")
        real_set_status(self, task_id, status)

    monkeypatch.setattr(ResultRepository, "add", fail_to_store)
    monkeypatch.setattr(TaskRepository, "set_status", refuse_first_interrupted)
    api = RunApi(create_app(), db)  # not the fixture: this test does the shutdown itself
    api.start()
    task_id = api.create_task("echo hi")
    run_id = api.start_run(task_id)
    message = f"Run {run_id} was not reconciled: OSError"
    api.wait_until(lambda: message in caplog.messages)
    assert db.task_status(task_id) == "running"
    api.stop()
    assert db.task_status(task_id) == "interrupted"


def test_fr02_run_id_taken_twice_is_logged_and_keeps_the_worker(db, caplog):
    task_id = db.add_task(status="running", command="true")
    runner = Runner(lambda: open_unit_of_work(db.engine), 5.0)

    async def scenario():
        async with runner.serve(max_concurrent=1, drain_timeout=5.0):
            runner.submit("run-1", task_id)
            runner.submit("run-1", task_id)

    with caplog.at_level(logging.ERROR):
        asyncio.run(scenario())
    assert caplog.messages == ["Run run-1 was not completed: KeyError"]
    assert db.task_status(task_id) == "done"
    assert db.count("task_results", "task_id", task_id) == 1


def test_fr02_run_completes_when_the_child_closes_its_pipes_before_exiting():
    script = "import os, time; os.close(1); os.close(2); time.sleep(0.3); os._exit(3)"
    outcome = asyncio.run(run_command(shlex.join([sys.executable, "-c", script]), 10.0))
    assert (outcome.exit_code, outcome.stdout_tail, outcome.stderr_tail) == (3, "", "")


def test_fr02_stored_durations_are_listed_shortest_first(db):
    task_id = db.add_task(status="done")
    for duration_ms in (30, 10, 20):
        db.insert("task_results", id=str(uuid.uuid4()), task_id=task_id, exit_code=0,
                  stdout_tail="", stderr_tail="", duration_ms=duration_ms, finished_at=EPOCH)
    with Session(db.engine) as session:
        assert ResultRepository(session).list_durations_ascending() == [10, 20, 30]
