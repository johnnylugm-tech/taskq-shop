# pragma: no error-handling - route handlers only; errors are answered by the middleware and the problem handlers
"""[FR-02] [FR-04] Task execution endpoints.

Every route names the scope it requires with `requires(...)` (FR-04).

Citations: SPEC.md:95-99; SPEC.md:112; SRS.md:45-51
"""

from http import HTTPStatus

from fastapi import APIRouter

from taskq_api.api.deps import AppRunner, RequestUnitOfWork, requires
from taskq_api.api.schemas import RunAccepted, RunHistory, RunOut
from taskq_api.models.records import Scope
from taskq_api.service.dbcall import run_blocking
from taskq_api.service.runner import runs as service

router = APIRouter(prefix="/v1/tasks/{task_id}", tags=["runs"])


@router.post(
    "/run",
    status_code=HTTPStatus.ACCEPTED,
    summary="Run a task",
    description="Start a run in the background. A task that is already running is rejected.",
    dependencies=[requires(Scope.WRITE)],
)
async def run_task(task_id: str, uow: RequestUnitOfWork, runner: AppRunner) -> RunAccepted:
    """[FR-02] Accept a run and return its id.

    Citations: SPEC.md:95; SRS.md:45
    """
    return RunAccepted(run_id=await service.start_run(uow, runner, task_id))


@router.get(
    "/runs",
    summary="List the runs of a task",
    description="List the finished runs of a task, newest first.",
    dependencies=[requires(Scope.READ)],
)
async def list_runs(task_id: str, uow: RequestUnitOfWork) -> RunHistory:
    """[FR-02] Return the run history of a task.

    Citations: SPEC.md:99; SRS.md:50
    """
    results = await run_blocking(service.list_runs, uow, task_id)
    return RunHistory(items=[RunOut.model_validate(result) for result in results])
