"""[FR-09] Failing tests for health checks and observability (TEST_SPEC.md, FR-09 cases 1-16).

HTTP cases run in-process with the lifespan entered (helpers shared with test_fr01, test_fr02,
test_fr03 and test_fr07); the server and CLI cases start real child processes. Nothing in the
product is mocked: a database that is "down" is one that really cannot be opened.

Names the specification leaves open, fixed here for the GREEN step:
# GREEN TODO: a failed /readyz is a problem document, 503 /errors/not-ready, whose detail contains
#   "database" or "migration": the check that failed, and only that one. A 200 names neither.
#   Any revision other than head fails, also a missing or an unknown one.
# GREEN TODO: GET /v1/metrics returns {"tasks": {<status>: count}, "latency_ms": {"p50", "p95",
#   "p99"}, "rate_limit_rejections": int}; the quantiles are null while there are no runs.
# GREEN TODO: taskq_api.config.Settings must have host: str, port: int, log_level: str and
#   log_format: str; load_settings() raises ValueError for a log value that is not listed.
# GREEN TODO: starting the app configures logging. Starting it again must not duplicate lines.
# GREEN TODO: the Makefile needs the target `run` of SAD D-9.
# GREEN TODO: `python -m taskq_api healthcheck` applies the readiness check to the configured
#   database, prints the failed check without a traceback and returns non-zero.
# GREEN TODO: the /readyz cases of test_fr03, test_fr05 and test_fr06 use a schema without a
#   revision. As test_fr03 announces, their databases must be stamped to head.
"""

import json
import logging
import os
import re
import signal
import socket
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from test_fr01 import AMPLE_TOKENS, EPOCH, PROBLEM_JSON
from test_fr02 import RunDatabase
from test_fr03 import KeyApi
from test_fr07 import MigratedDatabase, _downgrade, _run_as_stated, _upgrade

from taskq_api.__main__ import main
from taskq_api.app import create_app
from taskq_api.config import load_settings

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOT = PROJECT_ROOT / "03-development" / "src"
SERVER_START_S = 30.0
SERVER_STOP_S = 10.0
CLI_TIMEOUT_S = 60

CHECKS = ("database", "migration")
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
DB_PASSWORD = "s3cretpw"
# Port 1 refuses the connection, so this is a server that is really not there.
STOPPED_SERVER_URL = f"postgresql+pg8000://taskq:{DB_PASSWORD}@127.0.0.1:1/taskq"


# --- helpers ----------------------------------------------------------------

@contextmanager
def _running_app():
    """The app with its lifespan entered, configured by the current environment."""
    client = KeyApi(create_app())
    client.start()
    try:
        yield client
    finally:
        client.stop()


@pytest.fixture
def migrated_db(tmp_path, monkeypatch):
    """The configured database, at head."""
    database = MigratedDatabase(tmp_path / "taskq.db")
    monkeypatch.setenv("TASKQ_DB_URL", database.url)
    _upgrade("head")
    return database


@pytest.fixture
def metrics_db(tmp_path, monkeypatch):
    """A database with one API key per scope."""
    url = f"sqlite:///{tmp_path / 'taskq.db'}"
    monkeypatch.setenv("TASKQ_DB_URL", url)
    monkeypatch.setenv("TASKQ_RATE_BURST", str(AMPLE_TOKENS))
    database = RunDatabase(url)
    for scope in ("read", "write", "admin"):
        database.add_key(scope)
    yield database
    database.engine.dispose()


def _named_checks(text):
    return [check for check in CHECKS if check in text]


def _not_ready_detail(response):
    """The detail of a 503 problem document that names one failed check."""
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert body["type"] == "/errors/not-ready"
    assert body["status"] == 503
    assert len(_named_checks(body["detail"])) == 1
    return body["detail"]


@contextmanager
def _database_stopped(database, app):
    """Make the SQLite file impossible to open, and drop the connections that are open."""
    parked = database.path.with_suffix(".parked")
    database.path.rename(parked)
    database.path.mkdir()
    app.state.engine.dispose()
    try:
        yield
    finally:
        database.path.rmdir()
        parked.rename(database.path)


def _child_env(as_stated=False, **changes):
    """The environment of a child process; a change to None removes the variable."""
    env = os.environ.copy()
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    if as_stated:
        env.pop("PYTHONPATH", None)
    else:
        env["PYTHONPATH"] = str(SOURCE_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    for name, value in changes.items():
        if value is None:
            env.pop(name, None)
        else:
            env[name] = value
    return env


def _stop_group(process):
    """End the child with everything it started; `make` has uvicorn as a child."""
    for stop_signal in (signal.SIGTERM, signal.SIGKILL):
        deadline = time.monotonic() + SERVER_STOP_S
        pending_signal = stop_signal
        while time.monotonic() < deadline:
            process.poll()  # reaps the group leader
            try:
                os.killpg(process.pid, pending_signal)
            except ProcessLookupError:
                return
            except PermissionError:
                pass  # macOS: only zombies are left, which init is about to reap
            pending_signal = 0
            time.sleep(0.02)
    pytest.fail(f"process group {process.pid} did not end")


@contextmanager
def _server(command, env, port, log_path):
    """Run the server command from the project root, with its output in log_path."""
    with socket.socket() as probe:
        in_use = probe.connect_ex(("127.0.0.1", port)) == 0
    assert not in_use, f"port {port} is in use, so the answers would come from another server"
    with log_path.open("wb") as log:
        process = subprocess.Popen(command.split(), cwd=PROJECT_ROOT, env=env, stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True)
    try:
        yield process
    finally:
        _stop_group(process)


def _wait_for_healthz(process, port, log_path):
    """The first answer of /healthz; fails at once when the server process ends."""
    deadline = time.monotonic() + SERVER_START_S
    while time.monotonic() < deadline:
        assert process.poll() is None, log_path.read_text()
        try:
            return httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=5, trust_env=False)
        except httpx.TransportError:
            time.sleep(0.05)
    pytest.fail(f"no answer within {SERVER_START_S} s: {log_path.read_text()}")


def _uvicorn_arguments_of_make_run(tmp_path, host, port):
    """What `make run` passes to uvicorn, seen by a stand-in that prints its arguments."""
    stand_in = tmp_path / "bin" / "uvicorn"
    stand_in.parent.mkdir(exist_ok=True)
    stand_in.write_text('#!/bin/sh\necho "$@"\n')
    stand_in.chmod(0o755)
    env = _child_env(TASKQ_HOST=host, TASKQ_PORT=port)
    env["PATH"] = str(stand_in.parent) + os.pathsep + env["PATH"]
    completed = subprocess.run(["make", "run"], cwd=PROJECT_ROOT, env=env, check=False,
                               capture_output=True, text=True, timeout=CLI_TIMEOUT_S)
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.splitlines()[-1]


@contextmanager
def _logging_restored():
    """Undo what the app does to the process-wide loggers."""
    loggers = [logging.getLogger(), logging.getLogger("taskq_api")]
    saved = [(logger.level, logger.propagate, logger.handlers[:]) for logger in loggers]
    try:
        yield
    finally:
        for logger, (level, propagate, handlers) in zip(loggers, saved, strict=True):
            logger.setLevel(level)
            logger.propagate = propagate
            logger.handlers[:] = handlers


def _is_json_object(line):
    try:
        return isinstance(json.loads(line), dict)
    except ValueError:
        return False


# --- health -----------------------------------------------------------------

# MIRROR reads every parametrize signature against all cases that declare those names, so the
# Inputs that cases 1 and 8 share with other cases are locals there.
@pytest.mark.parametrize("state_mode", ["isolate_per_test"])
def test_fr09_healthz_returns_200_status_ok(migrated_db, state_mode):
    route, expected_status = "/healthz", "200"
    with _running_app() as api:
        response = api.send("GET", route)
    result_status = response.status_code
    assert result_status == int(expected_status)
    result_health_status = response.json()["status"]
    assert result_health_status == "ok"
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("db_state,revision,expected_status", [("up", "head", "200")])
def test_fr09_readyz_returns_200_when_db_up_and_at_head(
        migrated_db, db_state, revision, expected_status):
    with _running_app() as api:
        response = api.send("GET", "/readyz")
        result_status = response.status_code
        assert result_status == int(expected_status)
        result_failed_checks = _named_checks(response.text)
        assert len(result_failed_checks) == 0
        # Control: the 200 depends on the revision, not on the connection alone.
        _downgrade("-1")
        assert api.send("GET", "/readyz").status_code == 503
        _upgrade(revision)
        assert api.send("GET", "/readyz").status_code == int(expected_status)


@pytest.mark.parametrize("db_state,failed_check,expected_status", [("down", "database", "503")])
def test_fr09_readyz_returns_503_naming_db_unavailable(
        migrated_db, monkeypatch, db_state, failed_check, expected_status):
    # The database stops while the service runs, and comes back.
    with _running_app() as api:
        assert api.send("GET", "/readyz").status_code == 200
        with _database_stopped(migrated_db, api.app):
            response = api.send("GET", "/readyz")
            assert api.send("GET", "/healthz").status_code == 200  # the process is still alive
        result_status = response.status_code
        assert result_status == int(expected_status)
        result_detail = _not_ready_detail(response)
        assert failed_check in result_detail
        assert api.send("GET", "/readyz").status_code == 200

    # A database server that is not there when the service starts. Its driver reports the refused
    # connection with another exception class than SQLite does.
    monkeypatch.setenv("TASKQ_DB_URL", STOPPED_SERVER_URL)
    with _running_app() as api:
        response = api.send("GET", "/readyz")
    result_status = response.status_code
    assert result_status == int(expected_status)
    result_detail = _not_ready_detail(response)
    assert failed_check in result_detail
    assert DB_PASSWORD not in response.text


@pytest.mark.parametrize("revision,failed_check,expected_status", [("head-1", "migration", "503")])
def test_fr09_readyz_returns_503_naming_migration_behind_head(
        migrated_db, tmp_path, monkeypatch, revision, failed_check, expected_status):
    with _running_app() as api:
        assert api.send("GET", "/readyz").status_code == 200
        _downgrade("-1")
        behind = api.send("GET", "/readyz")
        # Fail closed: a revision this code does not know is not head either.
        migrated_db.execute("UPDATE alembic_version SET version_num = 'unknown'")
        unknown = api.send("GET", "/readyz")

    never_migrated = MigratedDatabase(tmp_path / "empty.db")
    monkeypatch.setenv("TASKQ_DB_URL", never_migrated.url)
    with _running_app() as api:
        missing = api.send("GET", "/readyz")

    for response in (behind, unknown, missing):
        result_status = response.status_code
        assert result_status == int(expected_status)
        result_detail = _not_ready_detail(response)
        assert failed_check in result_detail


# --- metrics ----------------------------------------------------------------

@pytest.mark.parametrize("scope,expected_status,seeded_done,seeded_failed,rejections",
                         [("admin", "200", "3", "1", "2")])
@pytest.mark.parametrize("seeded_durations,expected_p50,expected_p95,expected_p99",
                         [("60x10,36x100,4x1000", "10", "100", "1000")])
def test_fr09_metrics_reports_task_counts_latency_p50_p95_p99_and_rejections(
        metrics_db, scope, expected_status, seeded_done, seeded_failed, rejections,
        seeded_durations, expected_p50, expected_p95, expected_p99):
    with _running_app() as api:
        # Before the first run there is no latency to report, which is not an error.
        response = api.request("GET", "/v1/metrics", scope)
        assert response.status_code == int(expected_status)
        assert response.json()["latency_ms"] == {"p50": None, "p95": None, "p99": None}
        assert response.json()["rate_limit_rejections"] == 0
        assert not any(response.json()["tasks"].values())

        task_ids = [metrics_db.add_task(status="done") for _ in range(int(seeded_done))]
        task_ids += [metrics_db.add_task(status="failed") for _ in range(int(seeded_failed))]
        durations = []
        for group in seeded_durations.split(","):
            number, duration_ms = group.split("x")
            durations += [int(duration_ms)] * int(number)
        assert len(durations) == 100
        # Longest first, so that the quantiles need the sorted values.
        for position, duration_ms in enumerate(reversed(durations)):
            metrics_db.insert(
                "task_results", id=str(uuid.uuid4()), task_id=task_ids[position % len(task_ids)],
                exit_code=0, stdout_tail="", stderr_tail="", duration_ms=duration_ms,
                finished_at=EPOCH)
        # One rejection for each of two keys: the total covers all keys.
        metrics_db.execute("UPDATE rate_buckets SET rejected_total = 1 WHERE key_id IN "
                           "(SELECT id FROM api_keys WHERE scope <> 'admin')")
        response = api.request("GET", "/v1/metrics", scope)

    result_status = response.status_code
    assert result_status == int(expected_status)
    body = response.json()
    result_count_done, result_count_failed = body["tasks"]["done"], body["tasks"]["failed"]
    assert result_count_done == 3
    assert result_count_failed == 1
    assert sum(body["tasks"].values()) == len(task_ids)
    latency = body["latency_ms"]
    result_p50, result_p95, result_p99 = latency["p50"], latency["p95"], latency["p99"]
    assert result_p50 <= result_p95
    assert result_p95 <= result_p99
    assert result_p50 == float(expected_p50)
    assert result_p95 == float(expected_p95)
    assert result_p99 == float(expected_p99)
    result_rejections = body["rate_limit_rejections"]
    assert result_rejections == int(rejections)


@pytest.mark.parametrize("scope,route,expected_status", [("write", "/v1/metrics", "403")])
def test_fr09_metrics_requires_admin_scope(metrics_db, scope, route, expected_status):
    with _running_app() as api:
        response = api.request("GET", route, scope)
        assert api.send("GET", route).status_code == 401
    result_status = response.status_code
    assert result_status == int(expected_status)
    result_problem_type = response.json()["type"]
    assert result_problem_type == "/errors/forbidden"
    assert "tasks" not in response.json()


# --- listen address ---------------------------------------------------------

@pytest.mark.parametrize("command,host,port", [("make run", "127.0.0.1", "18765")])
def test_fr09_uvicorn_starts_app_on_configured_host_and_port(
        migrated_db, tmp_path, command, host, port):
    # Out of process: the real server, sharing the SQLite file.
    log_path = tmp_path / "server.log"
    env = _child_env(TASKQ_HOST=host, TASKQ_PORT=port)
    with _server(command, env, int(port), log_path) as process:
        result_status = _wait_for_healthz(process, port, log_path).status_code
        server_output = log_path.read_text()
    assert result_status == 200
    bound = re.search(r"running on http://([\d.]+):(\d+)", server_output)
    assert bound, server_output
    result_bound_port = int(bound.group(2))
    assert result_bound_port == int(port)
    assert bound.group(1) == host
    # The host above is also the default, so another one shows that TASKQ_HOST is read.
    assert _uvicorn_arguments_of_make_run(tmp_path, "192.0.2.1", port) == (
        f"taskq_api.app:app --host 192.0.2.1 --port {port}")


@pytest.mark.parametrize("launch", ["as_stated"])
def test_fr09_uvicorn_as_stated_command_serves_healthz(migrated_db, tmp_path, launch):
    command = "uvicorn taskq_api.app:app"
    # Out of process, launch="as_stated": the installed package, without PYTHONPATH.
    log_path = tmp_path / "server.log"
    env = _child_env(as_stated=True, TASKQ_HOST=None, TASKQ_PORT=None)
    with _server(command, env, 8000, log_path) as process:
        response = _wait_for_healthz(process, 8000, log_path)
        result_server_alive = process.poll() is None
        result_server_output = log_path.read_text()
    result_status = response.status_code
    assert result_status == 200
    assert response.json() == {"status": "ok"}
    assert result_server_alive == True  # noqa: E712 - TEST_SPEC predicate FR-09-S20
    result_import_error = re.search(
        r"ModuleNotFoundError|ImportError|Error loading ASGI app", result_server_output) is not None
    assert result_import_error == False  # noqa: E712 - TEST_SPEC predicate FR-09-S13
    assert "http://127.0.0.1:8000" in result_server_output


@pytest.mark.parametrize("env_host,env_port", [("", "")])
def test_fr09_host_port_config_defaults(tmp_path, monkeypatch, env_host, env_port):
    # SPEC_AMBIGUITY: an empty env value is read as "variable not set", the case of the default.
    assert (env_host, env_port) == ("", "")
    monkeypatch.delenv("TASKQ_HOST", raising=False)
    monkeypatch.delenv("TASKQ_PORT", raising=False)
    settings = load_settings()
    result_host, result_port = settings.host, settings.port
    assert result_host == "127.0.0.1"
    assert result_port == 8000
    assert isinstance(result_port, int)
    # The server gets its address from the Makefile, whose defaults must be the same.
    assert _uvicorn_arguments_of_make_run(tmp_path, None, None) == (
        "taskq_api.app:app --host 127.0.0.1 --port 8000")

    monkeypatch.setenv("TASKQ_HOST", "192.0.2.1")
    monkeypatch.setenv("TASKQ_PORT", "18765")
    assert (load_settings().host, load_settings().port) == ("192.0.2.1", 18765)


# --- logging ----------------------------------------------------------------

@pytest.mark.parametrize("env_level,env_format,expected_level,expected_format", [
    ("", "", "INFO", "json"),
    ("DEBUG", "text", "DEBUG", "text"),
    ("WARNING", "json", "WARNING", "json"),
    ("ERROR", "json", "ERROR", "json"),
    ("INFO", "text", "INFO", "text"),
])
def test_fr09_log_level_and_format_accept_listed_values_with_defaults(
        migrated_db, monkeypatch, capfd, env_level, env_format, expected_level, expected_format):
    # SPEC_AMBIGUITY: an empty env value is read as "variable not set", the case of the default.
    for name, value in (("TASKQ_LOG_LEVEL", env_level), ("TASKQ_LOG_FORMAT", env_format)):
        if value:
            monkeypatch.setenv(name, value)
        else:
            monkeypatch.delenv(name, raising=False)
    settings = load_settings()
    result_level, result_format = settings.log_level, settings.log_format
    assert result_level == expected_level
    assert result_format == expected_format

    # The running service applies both settings; started twice, it still logs each record once.
    with _logging_restored():
        with _running_app():
            pass
        with _running_app():
            capfd.readouterr()
            for level in LOG_LEVELS:
                logging.getLogger("taskq_api.fr09").log(getattr(logging, level), "probe-%s", level)
            captured = capfd.readouterr()
    lines = [line for line in (captured.out + captured.err).splitlines() if "probe-" in line]
    assert [re.search(r"probe-([A-Z]+)", line).group(1) for line in lines] == list(
        LOG_LEVELS[LOG_LEVELS.index(expected_level):])
    assert {_is_json_object(line) for line in lines} == {expected_format == "json"}

    # Only the listed values are accepted.
    for name, value in (("TASKQ_LOG_LEVEL", "LOUD"), ("TASKQ_LOG_FORMAT", "xml")):
        with monkeypatch.context() as patch:
            patch.setenv(name, value)
            with pytest.raises(ValueError, match=name):
                load_settings()


# --- healthcheck command ----------------------------------------------------

@pytest.mark.parametrize("command,launch,service_state", [
    ("python -m taskq_api healthcheck", "as_stated", "up"),
    ("python -m taskq_api healthcheck", "as_stated", "down"),
])
def test_fr09_healthcheck_command_reports_service_health(
        migrated_db, tmp_path, monkeypatch, capfd, command, launch, service_state):
    # SPEC_AMBIGUITY: no document says what healthcheck contacts. The SAD gives the command the
    # service layer and no network client, so it is the readiness check: "down" is a database
    # that cannot be opened or is not at head, and no server has to run for "up".
    def run_both():
        # Out of process, launch="as_stated": the installed package, without PYTHONPATH.
        completed = _run_as_stated(command)
        # Then in-process, so that coverage measures the same command.
        capfd.readouterr()
        with _logging_restored():
            own_exit_code = main(command.split()[3:])
        captured = capfd.readouterr()
        return ((completed.returncode, completed.stdout + completed.stderr),
                (own_exit_code, captured.out + captured.err))

    if service_state == "up":
        for result_exit_code, output in run_both():
            assert result_exit_code == 0, output
        return

    _downgrade("-1")
    behind_head = run_both()
    missing_file = tmp_path / "missing-directory" / "taskq.db"
    monkeypatch.setenv("TASKQ_DB_URL", f"sqlite:///{missing_file}")
    unreachable = run_both()
    for failed_check, runs in (("migration", behind_head), ("database", unreachable)):
        for result_exit_code, output in runs:
            assert result_exit_code != 0
            # An unknown command or a crash is non-zero too, but reports nothing.
            assert _named_checks(output) == [failed_check]
            assert "Traceback" not in output
