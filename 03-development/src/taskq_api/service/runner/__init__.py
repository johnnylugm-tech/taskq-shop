"""[FR-02] [FR-08] Background execution of accepted runs.

A fixed number of workers takes the runs from a queue. Shutdown drains the queue for a
limited time, then marks the tasks of the runs that did not finish as `interrupted`.

Citations: SPEC.md:95-98; SPEC.md:147-150; SAD.md:270-292
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractContextManager, asynccontextmanager, suppress
from datetime import datetime, timezone
from typing import cast

from taskq_api.models.records import RunResult, TaskStatus
from taskq_api.repository.session import UnitOfWork
from taskq_api.service.dbcall import run_blocking
from taskq_api.service.runner.process import Outcome, run_command

logger = logging.getLogger(__name__)


def _final_status(outcome: Outcome) -> TaskStatus:
    """[FR-02] Map the outcome of a run to the status of its task.

    Citations: SPEC.md:97; SRS.md:48
    """
    if outcome.exit_code is None:
        return TaskStatus.TIMEOUT
    return TaskStatus.DONE if outcome.exit_code == 0 else TaskStatus.FAILED


class Runner:
    """[FR-02] [FR-08] Executes runs on the event loop, independently of any request.

    Citations: SPEC.md:95-98; SPEC.md:147-150; SAD.md:239-240
    """

    def __init__(
        self, open_uow: Callable[[], AbstractContextManager[UnitOfWork]], task_timeout: float
    ) -> None:
        self._open_uow = open_uow
        self._task_timeout = task_timeout
        # Ids of the accepted runs that no worker has taken yet.
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        # Task id by run id, for every accepted run whose result is not stored yet.
        self._unfinished: dict[str, str] = {}

    def submit(self, run_id: str, task_id: str) -> None:
        """[FR-02] [FR-08] Queue a run of a task that is already marked running.

        Citations: SPEC.md:95; SPEC.md:148; SAD.md:239; SAD.md:284
        """
        self._unfinished[run_id] = task_id
        self._queue.put_nowait(run_id)

    @asynccontextmanager
    async def serve(self, max_concurrent: int, drain_timeout: float) -> AsyncIterator[None]:
        """[FR-08] Execute runs inside the context; drain them when it is left.

        A cancelled context is not drained: the task group cancels its workers, and the
        CancelledError propagates once the unfinished runs are marked.

        Citations: SPEC.md:147-150; SRS.md:132-136; SAD.md:284; SAD.md:291-292
        """
        try:
            async with asyncio.TaskGroup() as group:
                workers = [group.create_task(self._work()) for _ in range(max_concurrent)]
                yield
                await self.drain(drain_timeout)
                for worker in workers:
                    worker.cancel()
        finally:
            await run_blocking(self._mark_unfinished_interrupted)

    async def drain(self, timeout: float) -> None:
        """[FR-08] Wait until every accepted run has ended, at most `timeout` seconds.

        Citations: SPEC.md:147; SRS.md:133; SAD.md:240; SAD.md:291
        """
        with suppress(TimeoutError):
            async with asyncio.timeout(timeout):
                await self._queue.join()

    async def _work(self) -> None:
        """[FR-08] Execute queued runs one after the other until cancelled.

        Citations: SPEC.md:148; SRS.md:134; SAD.md:284
        """
        worker = cast(asyncio.Task[None], asyncio.current_task())
        # wait_for drops a cancellation that arrives just as the command ends (Python 3.11),
        # so the request itself is checked before another run is taken.
        while not worker.cancelling():
            run_id = await self._queue.get()
            try:
                await self._execute(run_id, self._unfinished[run_id])
            except Exception as error:
                # An escaping error would make the task group shut the service down. Only the
                # type is logged: database errors quote the command and its output.
                logger.error("Run %s was not completed: %s", run_id, type(error).__name__)
                await self._abandon(run_id)
            finally:
                self._queue.task_done()

    async def _execute(self, run_id: str, task_id: str) -> None:
        """[FR-02] Run the command of the task and record how it ended.

        Citations: SPEC.md:96-98; SAD.md:270-285
        """
        command = await run_blocking(self._load_command, task_id)
        outcome = await run_command(command, self._task_timeout)
        await run_blocking(self._record, run_id, task_id, outcome)

    async def _abandon(self, run_id: str) -> None:
        """[FR-08] Reconcile a run that could not be recorded, so its task is not left running.

        Best effort: the entry is dropped only once a terminal status is stored, so a
        still-failing database leaves it for the shutdown sweep instead.

        Citations: SPEC.md:147; SRS.md:48; SRS.md:133
        """
        task_id = self._unfinished.get(run_id)
        if task_id is None:
            return
        try:
            await run_blocking(self._set_interrupted, task_id)
        except Exception as error:
            logger.error("Run %s was not reconciled: %s", run_id, type(error).__name__)
            return
        del self._unfinished[run_id]

    def _set_interrupted(self, task_id: str) -> None:
        """[FR-08] Mark one task interrupted in its own transaction.

        Citations: SPEC.md:147; SRS.md:48
        """
        with self._open_uow() as uow, uow.transaction() as repositories:
            repositories.tasks.set_status(task_id, TaskStatus.INTERRUPTED)

    def _load_command(self, task_id: str) -> str:
        """[FR-02] Read the command to run.

        Citations: SPEC.md:96
        """
        with self._open_uow() as uow, uow.transaction() as repositories:
            return repositories.tasks.get_command(task_id)

    def _record(self, run_id: str, task_id: str, outcome: Outcome) -> None:
        """[FR-02] Store the result and the final status in one transaction.

        Citations: SPEC.md:97-98; SRS.md:48-49; SAD.md:281
        """
        result = RunResult(
            run_id=run_id,
            task_id=task_id,
            exit_code=outcome.exit_code,
            stdout_tail=outcome.stdout_tail,
            stderr_tail=outcome.stderr_tail,
            duration_ms=outcome.duration_ms,
            finished_at=datetime.now(timezone.utc),
        )
        with self._open_uow() as uow, uow.transaction() as repositories:
            repositories.results.add(result)
            repositories.tasks.set_status(task_id, _final_status(outcome))
        # Done here, not by the caller: a cancelled caller never learns of the commit.
        del self._unfinished[run_id]

    def _mark_unfinished_interrupted(self) -> None:
        """[FR-08] Mark the tasks of all runs without a stored result as interrupted.

        Citations: SPEC.md:147; SRS.md:133; SAD.md:291-292
        """
        with self._open_uow() as uow, uow.transaction() as repositories:
            for task_id in self._unfinished.values():
                repositories.tasks.set_status(task_id, TaskStatus.INTERRUPTED)
