"""Helpers of test_fr09.py."""

import json
import logging
import os
import signal
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from test_fr01 import PROBLEM_JSON


PROJECT_ROOT = Path(__file__).resolve().parents[3]
SOURCE_ROOT = PROJECT_ROOT / "03-development" / "src"
SERVER_START_S = 30.0
SERVER_STOP_S = 10.0
CLI_TIMEOUT_S = 60
CHECKS = ("database", "migration")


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
