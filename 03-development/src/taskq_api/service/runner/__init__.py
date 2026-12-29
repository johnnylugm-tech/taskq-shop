"""[FR-02] Background execution of accepted runs.

The worker limit, the graceful drain and the `interrupted` mark belong to FR-08. Until
then a run starts at once, and a run cut off by shutdown leaves its task `running`.

Citations: SPEC.md:95-98; SAD.md:270-292
"""

import asyncio
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime, timezone

from taskq_api.models.records import RunResult, TaskStatus
from taskq_api.repository.session import UnitOfWork
from taskq_api.service.dbcall import run_blocking
from taskq_api.service.runner.process import Outcome, run_command


def _final_status(outcome: Outcome) -> TaskStatus:
    """[FR-02] Map the outcome of a run to the status of its task.

    Citations: SPEC.md:97; SRS.md:48
    """
    if outcome.exit_code is None:
        return TaskStatus.TIMEOUT
    return TaskStatus.DONE if outcome.exit_code == 0 else TaskStatus.FAILED


class Runner:
    """[FR-02] Executes runs on the event loop, independently of any request.

    Citations: SPEC.md:95-98; SAD.md:239
    """

    def __init__(
        self, open_uow: Callable[[], AbstractContextManager[UnitOfWork]], task_timeout: float
    ) -> None:
        self._open_uow = open_uow
        self._task_timeout = task_timeout
        # The event loop holds only weak references to its tasks.
        self._runs: set[asyncio.Task[None]] = set()

    def submit(self, run_id: str, task_id: str) -> None:
        """[FR-02] Start a run of a task that is already marked running.

        Citations: SPEC.md:95; SAD.md:239
        """
        run = asyncio.create_task(self._execute(run_id, task_id))
        self._runs.add(run)
        run.add_done_callback(self._runs.discard)

    async def stop(self) -> None:
        """[FR-02] Cancel the runs in flight and wait until their processes are gone.

        Citations: SAD.md:286-288
        """
        for run in self._runs:
            run.cancel()
        await asyncio.gather(*self._runs, return_exceptions=True)

    async def _execute(self, run_id: str, task_id: str) -> None:
        """[FR-02] Run the command of the task and record how it ended.

        Citations: SPEC.md:96-98; SAD.md:270-285
        """
        command = await run_blocking(self._load_command, task_id)
        outcome = await run_command(command, self._task_timeout)
        await run_blocking(self._record, run_id, task_id, outcome)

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
