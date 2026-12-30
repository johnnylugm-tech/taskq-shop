"""Bug-hunt round 1 repro for service/runner/process.py.

Findings:
- service/runner/process.py#1: completion gated on pipe EOF, not process exit, so a
  descendant that inherits and holds stdout/stderr forces a finished command to be
  reported as TIMEOUT and pins the worker for the whole task_timeout.
- service/runner/process.py#2: _kill_and_reap sends os.killpg using the pid of a child
  that _finish already reaped on the normal path; that pid may have been recycled.
- service/runner/process#1: a descendant that starts its own session (setsid/daemon)
  escapes the process-group kill and outlives the call; the docstring must not promise
  otherwise, and the run must not be reported as a false TIMEOUT because of it.
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))  # the tests/ root

import asyncio
import os
import shlex
import signal
import time
from contextlib import suppress

from support.fr08 import ChildRecorder

from taskq_api.service.runner.process import run_command


def _kill_group(pid):
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)


def _run(command, timeout, reap):
    """Run a command on a dedicated loop, reap any survivors, then close cleanly.

    Reaping before the loop closes lets the subprocess transports release their pipes,
    so a descendant left holding them does not raise a teardown warning at GC.
    """
    recorder = ChildRecorder(asyncio.create_subprocess_exec)
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    original = asyncio.create_subprocess_exec
    asyncio.create_subprocess_exec = recorder
    try:
        started = time.monotonic()
        outcome = loop.run_until_complete(run_command(command, timeout))
        elapsed = time.monotonic() - started
        reap(recorder)
        loop.run_until_complete(asyncio.sleep(0.05))
        return outcome, elapsed, recorder
    finally:
        asyncio.create_subprocess_exec = original
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()
        asyncio.set_event_loop(None)


def test_bughunt_completion_follows_process_exit_not_pipe_eof():
    # The main process exits 0 at once but a backgrounded child inherits stdout/stderr
    # and holds the pipe open past the timeout.
    def reap(recorder):
        for process in recorder.processes:
            _kill_group(process.pid)

    outcome, elapsed, _ = _run("sh -c 'sleep 5 & echo done'", 3.0, reap)
    assert outcome.exit_code == 0  # pre-fix: None (reported as TIMEOUT)
    assert elapsed < 2.5  # pre-fix: ~3.0 (held for the whole timeout)


def test_bughunt_no_group_signal_to_reaped_child(monkeypatch):
    # A clean, fast command with no survivors leaves nothing to kill, so no group
    # signal must be sent to the (already reaped) child pid.
    import taskq_api.service.runner.process as process_module

    signalled = []
    real_killpg = os.killpg

    def recording_killpg(pgid, sig):
        signalled.append(pgid)
        return real_killpg(pgid, sig)

    monkeypatch.setattr(process_module.os, "killpg", recording_killpg)
    _, _, recorder = _run("true", 5.0, lambda recorder: None)
    child_pid = recorder.processes[0].pid
    assert child_pid not in signalled  # pre-fix: killpg(child_pid) runs after the reap


def test_bughunt_escaped_descendant_is_not_a_false_timeout(tmp_path):
    # A grandchild that calls setsid() detaches into its own session and keeps the
    # pipe open. The started child still exited 0, so the run must be reported as such
    # promptly, not as a TIMEOUT. The detached daemon escapes the group kill (a
    # documented POSIX limitation); the test reaps it by the pid it records.
    marker = tmp_path / "daemon.pid"
    daemon = (
        "import os,sys,time\n"
        "r,w=os.pipe()\n"
        "pid=os.fork()\n"
        "if pid>0:\n"
        "    os.close(w); os.read(r,1); os._exit(0)\n"
        "os.close(r)\n"
        "os.setsid()\n"
        f"open({str(marker)!r},'w').write(str(os.getpid()))\n"
        "os.write(w,b'x'); os.close(w)\n"
        "time.sleep(30)\n"
    )
    command = shlex.join([sys.executable, "-c", daemon])

    def reap(recorder):
        with suppress(FileNotFoundError, ValueError, ProcessLookupError):
            os.kill(int(marker.read_text()), signal.SIGKILL)

    outcome, elapsed, _ = _run(command, 3.0, reap)
    assert outcome.exit_code == 0  # pre-fix: None (false TIMEOUT)
    assert elapsed < 2.5  # pre-fix: ~3.0
