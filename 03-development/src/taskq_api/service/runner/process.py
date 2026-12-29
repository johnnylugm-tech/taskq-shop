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
    """[FR-02] Drain both pipes together, so neither can block the child, then reap it.

    Citations: SAD.md:286-289
    """
    # Both streams exist because _start always starts the child with pipes.
    await asyncio.gather(
        stdout.read_from(cast(asyncio.StreamReader, process.stdout)),
        stderr.read_from(cast(asyncio.StreamReader, process.stderr)),
    )
    return await process.wait()


async def _kill_and_reap(process: Process) -> None:
    """[FR-02] [FR-08] Kill what is left of the process group and reap the child.

    The group may be gone already; macOS reports a group of zombies as a
    permission error.

    Citations: SPEC.md:149; SAD.md:286-288; SRS.md:135
    """
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    with suppress(ProcessLookupError):
        process.kill()
    await process.wait()


async def run_command(command: str, timeout: float) -> Outcome:
    """[FR-02] [FR-08] Run the command and return its outcome; no child outlives this call.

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
