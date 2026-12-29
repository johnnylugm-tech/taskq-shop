"""[FR-01] Task rules: validation, create, read, list and delete.

Citations: SPEC.md:83-91; SRS.md:26-35
"""

import base64
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from taskq_api.errors import ConflictError, NotFoundError, ValidationFailedError
from taskq_api.models.records import PageKey, Task, TaskStatus
from taskq_api.repository.session import Repositories, UnitOfWork

MAX_COMMAND_LENGTH = 1000
FORBIDDEN_CHARACTERS = frozenset(";|&$><`")
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_MICROSECOND = timedelta(microseconds=1)


@dataclass(frozen=True)
class TaskList:
    """[FR-01] One page of tasks and the cursor of the next page, if any.

    Citations: SPEC.md:85; SRS.md:33
    """

    items: list[Task]
    next_cursor: str | None


def validate_command(command: str) -> None:
    """[FR-01] Raise ValidationFailedError when the command breaks a rule.

    A command of only whitespace counts as empty: it names no program to run.

    Citations: SPEC.md:88; SRS.md:30
    """
    if not command.strip():
        raise ValidationFailedError("The command must not be empty.")
    if len(command) > MAX_COMMAND_LENGTH:
        raise ValidationFailedError(
            f"The command must not exceed {MAX_COMMAND_LENGTH} characters."
        )
    if "\0" in command:
        raise ValidationFailedError("The command must not contain a NUL character.")
    if not FORBIDDEN_CHARACTERS.isdisjoint(command):
        raise ValidationFailedError("The command contains a forbidden character.")
    try:
        command.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValidationFailedError("The command must be encodable as UTF-8.") from error


def _encode_cursor(task: Task) -> str:
    """[FR-01] Encode the sort key of a task as an opaque cursor.

    Citations: SPEC.md:90; SRS.md:33
    """
    microseconds = (task.created_at - _EPOCH) // _MICROSECOND
    return base64.urlsafe_b64encode(f"{microseconds}|{task.id}".encode()).decode()


def _decode_cursor(cursor: str) -> PageKey:
    """[FR-01] Decode a client-supplied cursor, rejecting anything malformed.

    Citations: SPEC.md:90; SRS.md:33
    """
    try:
        payload = base64.b64decode(cursor, altchars=b"-_", validate=True).decode()
        microseconds, task_id = payload.split("|")
        return PageKey(
            created_at=_EPOCH + int(microseconds) * _MICROSECOND,
            id=str(uuid.UUID(task_id)),
        )
    except (ValueError, OverflowError) as error:
        raise ValidationFailedError("The cursor is malformed.") from error


def _require_task(repositories: Repositories, task_id: str) -> Task:
    """[FR-01] Return the task or raise NotFoundError, inside the caller's transaction.

    Citations: SPEC.md:89; SRS.md:32
    """
    task = repositories.tasks.get(task_id)
    if task is None:
        raise NotFoundError("The task does not exist.")
    return task


def create_task(uow: UnitOfWork, command: str, name: str | None) -> Task:
    """[FR-01] Validate and store a new pending task.

    Citations: SPEC.md:83; SRS.md:26; SRS.md:30-31
    """
    validate_command(command)
    task = Task(
        id=str(uuid.uuid4()),
        command=command,
        name=name,
        status=TaskStatus.PENDING,
        created_at=datetime.now(timezone.utc),
    )
    with uow.transaction() as repositories:
        repositories.tasks.add(task)
    return task


def get_task(uow: UnitOfWork, task_id: str) -> Task:
    """[FR-01] Return the task or raise NotFoundError.

    Citations: SPEC.md:84; SRS.md:27; SRS.md:32
    """
    with uow.transaction() as repositories:
        return _require_task(repositories, task_id)


def list_tasks(
    uow: UnitOfWork, status: TaskStatus | None, limit: int, cursor: str | None
) -> TaskList:
    """[FR-01] Return one page, newest first, reading one extra row to detect a next page.

    Citations: SPEC.md:85; SPEC.md:90; SRS.md:28; SRS.md:33
    """
    after = None if cursor is None else _decode_cursor(cursor)
    with uow.transaction() as repositories:
        tasks = repositories.tasks.list_newest_first(status, after, limit + 1)
    items = tasks[:limit]
    next_cursor = _encode_cursor(items[-1]) if len(tasks) > limit else None
    return TaskList(items=items, next_cursor=next_cursor)


def delete_task(uow: UnitOfWork, task_id: str) -> None:
    """[FR-01] Delete a task and its results in one transaction, unless it is running.

    Citations: SPEC.md:86; SRS.md:29; SRS.md:32; SRS.md:35
    """
    with uow.transaction() as repositories:
        _require_task(repositories, task_id)
        if not repositories.tasks.delete_unless_running(task_id):
            raise ConflictError("A running task cannot be deleted.")
