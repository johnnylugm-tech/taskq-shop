"""[FR-01] [FR-02] [FR-09] Task queries.

Citations: SPEC.md:83-91; SPEC.md:97; SPEC.md:158; SRS.md:26-35; SRS.md:48
"""

from sqlalchemy import ColumnElement, and_, delete, func, select, tuple_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from taskq_api.errors import ConflictError
from taskq_api.models.records import PageKey, Task, TaskStatus
from taskq_api.repository.orm import TaskResultRow, TaskRow


def _to_record(row: TaskRow) -> Task:
    """[FR-01] Detach a row from the session.

    Citations: SPEC.md:308
    """
    return Task(
        id=row.id,
        command=row.command,
        name=row.name,
        status=TaskStatus(row.status),
        created_at=row.created_at,
    )


def _is_not_running(task_id: str) -> ColumnElement[bool]:
    """[FR-01] [FR-02] Match the task with this id unless it is running.

    Citations: SPEC.md:86; SPEC.md:97; SRS.md:35; SRS.md:48
    """
    return and_(TaskRow.id == task_id, TaskRow.status != TaskStatus.RUNNING.value)


class TaskRepository:
    """[FR-01] Reads and writes tasks inside the caller's transaction.

    Citations: SPEC.md:83-91
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, task: Task) -> None:
        """[FR-01] Insert a task; the unique index decides whether its name is free.

        Citations: SPEC.md:88; SRS.md:31
        """
        self._session.add(
            TaskRow(
                id=task.id,
                command=task.command,
                name=task.name,
                status=task.status.value,
                created_at=task.created_at,
            )
        )
        try:
            self._session.flush()
        except IntegrityError as error:
            raise ConflictError("A task with this name already exists.") from error

    def get(self, task_id: str) -> Task | None:
        """[FR-01] Return the task, or None when the id is unknown.

        Citations: SPEC.md:84; SRS.md:27
        """
        row = self._session.get(TaskRow, task_id)
        return None if row is None else _to_record(row)

    def list_newest_first(
        self, status: TaskStatus | None, after: PageKey | None, limit: int
    ) -> list[Task]:
        """[FR-01] Return up to `limit` tasks that sort after the given key.

        Citations: SPEC.md:90; SRS.md:28; SRS.md:33
        """
        sort_columns = (TaskRow.created_at, TaskRow.id)
        query = select(TaskRow).order_by(*(column.desc() for column in sort_columns))
        if status is not None:
            query = query.where(TaskRow.status == status.value)
        if after is not None:
            query = query.where(tuple_(*sort_columns) < (after.created_at, after.id))
        return [_to_record(row) for row in self._session.scalars(query.limit(limit))]

    def count_by_status(self) -> dict[TaskStatus, int]:
        """[FR-09] Return the number of tasks of each status that occurs.

        Citations: SPEC.md:158; SRS.md:148
        """
        rows = self._session.execute(
            select(TaskRow.status, func.count()).group_by(TaskRow.status)
        )
        return {TaskStatus(status): number for status, number in rows}

    def get_command(self, task_id: str) -> str:
        """[FR-02] Return the command of a task that is known to exist.

        Citations: SPEC.md:96
        """
        return self._session.scalars(select(TaskRow.command).where(TaskRow.id == task_id)).one()

    def mark_running_unless_running(self, task_id: str) -> bool:
        """[FR-02] Set the task to running; False when it is unknown or already running.

        The status is checked in the UPDATE itself, so one of several callers wins.

        Citations: SPEC.md:97; SRS.md:45; SRS.md:48; SAD.md:39
        """
        started_ids = self._session.scalars(
            update(TaskRow)
            .where(_is_not_running(task_id))
            .values(status=TaskStatus.RUNNING.value)
            .returning(TaskRow.id)
        )
        return started_ids.first() is not None

    def set_status(self, task_id: str, status: TaskStatus) -> None:
        """[FR-02] Set the status of a task.

        Citations: SPEC.md:97; SRS.md:48
        """
        self._session.execute(
            update(TaskRow).where(TaskRow.id == task_id).values(status=status.value)
        )

    def delete_unless_running(self, task_id: str) -> bool:
        """[FR-01] Delete the results and the task; False when no task row was deleted.

        The caller must roll back on False, because the results are already gone.
        Checking the status in the DELETE itself closes the race with a starting run.

        Citations: SPEC.md:86; SRS.md:29; SRS.md:35
        """
        self._session.execute(delete(TaskResultRow).where(TaskResultRow.task_id == task_id))
        deleted_ids = self._session.scalars(
            delete(TaskRow)
            .where(_is_not_running(task_id))
            .returning(TaskRow.id)
        )
        return deleted_ids.first() is not None
