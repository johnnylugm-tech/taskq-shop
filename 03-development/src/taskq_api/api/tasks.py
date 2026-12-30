# pragma: no error-handling - route handlers only; errors are answered by the middleware and the problem handlers
"""[FR-01] [FR-04] Task CRUD endpoints.

Every route names the scope it requires with `requires(...)` (FR-04).

Citations: SPEC.md:79-91; SPEC.md:112; SRS.md:26-35
"""

from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Query

from taskq_api.api.deps import RequestUnitOfWork, requires
from taskq_api.api.schemas import TaskCreate, TaskOut, TaskPage
from taskq_api.models.records import Scope, TaskStatus
from taskq_api.service import tasks as service
from taskq_api.service.dbcall import run_blocking

DEFAULT_LIMIT = 50
MAX_LIMIT = 200

router = APIRouter(prefix="/v1/tasks", tags=["tasks"])


@router.post(
    "",
    status_code=HTTPStatus.CREATED,
    summary="Create a task",
    description="Store a pending task. The optional name must be unique.",
    dependencies=[requires(Scope.WRITE)],
)
async def create_task(body: TaskCreate, uow: RequestUnitOfWork) -> TaskOut:
    """[FR-01] Create a task and return it with its id.

    Citations: SPEC.md:83; SRS.md:26
    """
    task = await run_blocking(service.create_task, uow, body.command, body.name)
    return TaskOut.model_validate(task)


@router.get(
    "",
    summary="List tasks",
    description="List tasks newest first. Pass next_cursor as cursor to get the next page.",
    dependencies=[requires(Scope.READ)],
)
async def list_tasks(
    uow: RequestUnitOfWork,
    status: TaskStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> TaskPage:
    """[FR-01] Return one page of tasks.

    Citations: SPEC.md:85; SPEC.md:90-91; SRS.md:28; SRS.md:33-34
    """
    page = await run_blocking(service.list_tasks, uow, status, limit, cursor)
    return TaskPage.model_validate(page)


@router.get(
    "/{task_id}",
    summary="Get a task",
    description="Return all fields of one task.",
    dependencies=[requires(Scope.READ)],
)
async def get_task(task_id: str, uow: RequestUnitOfWork) -> TaskOut:
    """[FR-01] Return one task.

    Citations: SPEC.md:84; SRS.md:27; SRS.md:32
    """
    return TaskOut.model_validate(await run_blocking(service.get_task, uow, task_id))


@router.delete(
    "/{task_id}",
    status_code=HTTPStatus.NO_CONTENT,
    summary="Delete a task",
    description="Delete a task and its results. A running task is not deleted.",
    dependencies=[requires(Scope.ADMIN)],
)
async def delete_task(task_id: str, uow: RequestUnitOfWork) -> None:
    """[FR-01] Delete one task together with its results.

    Citations: SPEC.md:86; SRS.md:29; SRS.md:35
    """
    await run_blocking(service.delete_task, uow, task_id)
