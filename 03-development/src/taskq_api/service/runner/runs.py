# pragma: no error-handling - database errors roll back in UnitOfWork.transaction and are answered by the middleware
"""[FR-02] Accept runs and list the run history of a task.

Citations: SPEC.md:95-99; SRS.md:45-50
"""

import asyncio
import uuid

from taskq_api.errors import ConflictError
from taskq_api.models.records import RunResult
from taskq_api.repository.session import UnitOfWork
from taskq_api.service.dbcall import run_blocking
from taskq_api.service.runner import Runner
from taskq_api.service.tasks import require_task


def _mark_running(uow: UnitOfWork, task_id: str) -> None:
    """[FR-02] Claim the task for a new run, or raise NotFoundError or ConflictError.

    Citations: SPEC.md:97; SRS.md:45; SRS.md:48; SAD.md:39
    """
    with uow.transaction() as repositories:
        if not repositories.tasks.mark_running_unless_running(task_id):
            require_task(repositories, task_id)
            raise ConflictError("The task is already running.")


async def _claim_and_submit(uow: UnitOfWork, runner: Runner, task_id: str, run_id: str) -> None:
    """[FR-02] Mark the task running and enqueue the run, as one cancellation-safe unit.

    Citations: SPEC.md:95; SRS.md:45; SAD.md:270-285
    """
    await run_blocking(_mark_running, uow, task_id)
    runner.submit(run_id, task_id)


async def start_run(uow: UnitOfWork, runner: Runner, task_id: str) -> str:
    """[FR-02] Start a new run in the background and return its id.

    The claim and the enqueue are shielded together: run_blocking commits the running
    status even when the caller is cancelled, so submitting must not be skipped, or the
    task would be stranded running without any run to execute or interrupt it.

    Citations: SPEC.md:95; SRS.md:45; SAD.md:270-285
    """
    run_id = str(uuid.uuid4())
    await asyncio.shield(_claim_and_submit(uow, runner, task_id, run_id))
    return run_id


def list_runs(uow: UnitOfWork, task_id: str) -> list[RunResult]:
    """[FR-02] Return the finished runs, newest first, or raise NotFoundError.

    Citations: SPEC.md:99; SRS.md:50
    """
    with uow.transaction() as repositories:
        require_task(repositories, task_id)
        return repositories.results.list_newest_first(task_id)
