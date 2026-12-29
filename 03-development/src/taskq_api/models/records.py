"""[FR-01] Task records passed between the layers.

Citations: SPEC.md:308; SPEC.md:97
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class TaskStatus(StrEnum):
    """[FR-01] States of a task.

    Citations: SPEC.md:97; SPEC.md:147
    """

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    TIMEOUT = "timeout"
    INTERRUPTED = "interrupted"


@dataclass(frozen=True)
class Task:
    """[FR-01] One task, detached from the database.

    Citations: SPEC.md:308
    """

    id: str
    command: str
    name: str | None
    status: TaskStatus
    created_at: datetime


@dataclass(frozen=True)
class PageKey:
    """[FR-01] Sort key of the last task on a page.

    Citations: SPEC.md:90; SRS.md:33
    """

    created_at: datetime
    id: str
