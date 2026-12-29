"""[FR-01] Request and response bodies of the task endpoints.

Citations: SPEC.md:83-86; SRS.md:26-28
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from taskq_api.models.records import TaskStatus


class TaskCreate(BaseModel):
    """[FR-01] Body of `POST /v1/tasks`; unknown fields such as tags are rejected.

    Citations: SPEC.md:83; SRS.md:26
    """

    model_config = ConfigDict(extra="forbid")

    command: str
    name: str | None = None


class TaskOut(BaseModel):
    """[FR-01] All fields of a task.

    Citations: SPEC.md:84; SRS.md:27
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    command: str
    name: str | None
    status: TaskStatus
    created_at: datetime


class TaskPage(BaseModel):
    """[FR-01] One page of tasks; `next_cursor` is null on the last page.

    Citations: SPEC.md:85; SRS.md:28; SRS.md:33
    """

    model_config = ConfigDict(from_attributes=True)

    items: list[TaskOut]
    next_cursor: str | None
