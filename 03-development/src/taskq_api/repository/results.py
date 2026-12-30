# pragma: no error-handling - database errors roll back in UnitOfWork.transaction and are answered by the middleware
"""[FR-02] [FR-09] Run result queries.

Citations: SPEC.md:98-99; SPEC.md:158; SRS.md:49-50
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from taskq_api.models.records import RunResult
from taskq_api.repository.orm import TaskResultRow


class ResultRepository:
    """[FR-02] Reads and writes run results inside the caller's transaction.

    Citations: SPEC.md:98-99
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, result: RunResult) -> None:
        """[FR-02] Insert the result of a finished run.

        Citations: SPEC.md:98; SRS.md:49
        """
        self._session.add(
            TaskResultRow(
                id=result.run_id,
                task_id=result.task_id,
                exit_code=result.exit_code,
                stdout_tail=result.stdout_tail,
                stderr_tail=result.stderr_tail,
                duration_ms=result.duration_ms,
                finished_at=result.finished_at,
            )
        )

    def list_newest_first(self, task_id: str) -> list[RunResult]:
        """[FR-02] Return every result of the task; the id breaks ties in time.

        Citations: SPEC.md:99; SRS.md:50
        """
        query = (
            select(TaskResultRow)
            .where(TaskResultRow.task_id == task_id)
            .order_by(TaskResultRow.finished_at.desc(), TaskResultRow.id.desc())
        )
        return [
            RunResult(
                run_id=row.id,
                task_id=row.task_id,
                exit_code=row.exit_code,
                stdout_tail=row.stdout_tail,
                stderr_tail=row.stderr_tail,
                duration_ms=row.duration_ms,
                finished_at=row.finished_at,
            )
            for row in self._session.scalars(query)
        ]

    def list_durations_ascending(self) -> list[int]:
        """[FR-09] Return the duration of every stored run in ms, shortest first.

        Citations: SPEC.md:158; SRS.md:148; SAD.md:317
        """
        query = select(TaskResultRow.duration_ms).order_by(TaskResultRow.duration_ms)
        return list(self._session.scalars(query))
