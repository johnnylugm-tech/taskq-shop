"""[FR-02] [FR-08] Run one task command as a child process, without a shell.

Citations: SPEC.md:96; SPEC.md:149-150; SRS.md:46; SAD.md:286-290
"""

import asyncio
import os
import shlex
import signal
import time
from asyncio.subprocess import DEVNULL, PIPE, Process
from contextlib import suppress
from dataclasses import dataclass
from typing import cast

from taskq_api.models.redaction import REDACTED, redact

TAIL_CHARACTERS = 2000
LINE_LIMIT_BYTES = 64 * 1024
EXIT_CODE_NOT_STARTED = 127  # what a shell reports for a command it cannot find
EXIT_POLL_S = 0.02  # how often to check for the child's exit while draining its pipes
DRAIN_AFTER_EXIT_S = 0.25  # how long to keep draining the pipes once the child has exited


@dataclass(frozen=True)
class Outcome:
    """[FR-02] How a command ended; `exit_code` is None when it hit the timeout.

    Citations: SPEC.md:98; SRS.md:49
    """

    exit_code: int | None
    stdout_tail: str
    stderr_tail: str
    duration_ms: int


def _line_text(line: bytes) -> str:
    """[FR-02] [NFR-04] Decode and redact a line; an overlong one is not kept.

    PostgreSQL text cannot hold NUL, so it is replaced like an undecodable byte.

    Citations: SAD.md:289-290
    """
    if len(line) > LINE_LIMIT_BYTES:
        return REDACTED
    return redact(line.decode("utf-8", errors="replace").replace("\0", "\ufffd"))


class _OutputTail:
    """[FR-02] Last characters of a stream, still readable when reading is cancelled.

    Citations: SRS.md:49; SAD.md:289-290
    """

    def __init__(self) -> None:
        self._complete = ""
        self._open_line = b""

    async def read_from(self, stream: asyncio.StreamReader) -> None:
        """[FR-02] Consume the stream to its end in bounded memory.

        Citations: SAD.md:289-290
        """
        while chunk := await stream.read(LINE_LIMIT_BYTES):
            *lines, open_line = (self._open_line + chunk).split(b"\n")
            text = "".join(_line_text(line) + "\n" for line in lines)
            self._complete = (self._complete + text)[-TAIL_CHARACTERS:]
            # One byte over the limit is enough to recognise the line as overlong.
            self._open_line = open_line[: LINE_LIMIT_BYTES + 1]

    def text(self) -> str:
        """[FR-02] Return the last characters read so far.

        Citations: SRS.md:49
        """
        return (self._complete + _line_text(self._open_line))[-TAIL_CHARACTERS:]


def _child_environment() -> dict[str, str]:
    """[FR-02] Copy the environment without the service's own settings.

    Citations: SAD.md:43; SAD.md:602-603
    """
    return {name: value for name, value in os.environ.items() if not name.startswith("TASKQ_")}


async def _start(command: str) -> Process:
    """[FR-02] [FR-08] Start the command in its own session, with both outputs piped.

    Raises ValueError for an unbalanced quote and OSError for a program that cannot run.

    Citations: SPEC.md:96; SRS.md:46; SAD.md:286-288
    """
    return await asyncio.create_subprocess_exec(
        *shlex.split(command),
        stdin=DEVNULL,
        stdout=PIPE,
        stderr=PIPE,
        env=_child_environment(),
        start_new_session=True,
    )


async def _finish(process: Process, stdout: _OutputTail, stderr: _OutputTail) -> int:
    """[FR-02] Drain both pipes while waiting for the child to exit, then return its code.

    Completion follows the child's exit, not pipe EOF: `process.wait()` resolves only once
    the pipes reach EOF, which a descendant that inherits and holds them open can prevent,
    so the exit is observed from `returncode` instead. The pipes are drained throughout so
    a full one cannot block the child, and once it has exited the drains get a short grace
    to flush what is buffered before they are abandoned.

    Citations: SAD.md:286-289
    """
    # Both streams exist because _start always starts the child with pipes.
    drains = [
        asyncio.ensure_future(stdout.read_from(cast(asyncio.StreamReader, process.stdout))),
        asyncio.ensure_future(stderr.read_from(cast(asyncio.StreamReader, process.stderr))),
    ]
    try:
        while process.returncode is None:
            _, pending = await asyncio.wait(drains, timeout=EXIT_POLL_S)
            if not pending:  # both pipes reached EOF; the exit status is imminent
                break
        if process.returncode is None:
            await process.wait()
        else:
            await asyncio.wait(drains, timeout=DRAIN_AFTER_EXIT_S)
        return cast(int, process.returncode)
    finally:
        for drain in drains:
            drain.cancel()
        await asyncio.gather(*drains, return_exceptions=True)


async def _kill_and_reap(process: Process) -> None:
    """[FR-02] [FR-08] Kill what is left of the process group and reap the child.

    The group is signalled only while the leader has not exited yet, so its id is still
    reserved and the signal cannot land on a recycled, unrelated group. The group may be
    gone already; macOS reports a group of zombies as a permission error.

    Citations: SPEC.md:149; SAD.md:286-288; SRS.md:135
    """
    if process.returncode is None:
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
    with suppress(ProcessLookupError):
        process.kill()
    await process.wait()


async def run_command(command: str, timeout: float) -> Outcome:
    """[FR-02] [FR-08] Run the command and return its outcome; the child and its group are reaped.

    On timeout or cancellation the child's process group is killed and the child reaped,
    so no supervised process survives. A descendant that puts itself in a new session
    (setsid/daemon) leaves that group and cannot be reached; such a process may outlive
    the call, as with ordinary shell backgrounding.

    A command that cannot be started (unbalanced quote, unknown program) is an
    ordinary failed run, not an error of the service.

    Citations: SPEC.md:96; SPEC.md:149-150; SRS.md:46-47; SRS.md:135-136; SAD.md:286-290
    """
    started = time.monotonic()
    stdout, stderr = _OutputTail(), _OutputTail()
    try:
        process = await _start(command)
    except (OSError, ValueError):
        return Outcome(EXIT_CODE_NOT_STARTED, "", "The command could not be started.", 0)
    try:
        exit_code = await asyncio.wait_for(_finish(process, stdout, stderr), timeout)
    except TimeoutError:
        exit_code = None
    finally:
        await _kill_and_reap(process)
    duration_ms = int((time.monotonic() - started) * 1000)
    return Outcome(exit_code, stdout.text(), stderr.text(), duration_ms)
