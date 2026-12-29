"""[FR-01] [FR-02] [FR-03] Task, run and API key records passed between the layers.

Citations: SPEC.md:308-309; SPEC.md:312; SPEC.md:97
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
class RunResult:
    """[FR-02] One finished run; `exit_code` is None when it hit the timeout.

    Citations: SPEC.md:98; SPEC.md:312; SRS.md:49
    """

    run_id: str
    task_id: str
    exit_code: int | None
    stdout_tail: str
    stderr_tail: str
    duration_ms: int
    finished_at: datetime


class Scope(StrEnum):
    """[FR-03] Scopes an API key can carry.

    Citations: SPEC.md:69; SPEC.md:105
    """

    READ = "read"
    WRITE = "write"
    ADMIN = "admin"


@dataclass(frozen=True)
class ApiKey:
    """[FR-03] One API key; only its hash is known.

    Citations: SPEC.md:104; SPEC.md:309; SRS.md:60
    """

    id: str
    key_hash: str
    scope: Scope
    created_at: datetime
    revoked_at: datetime | None

    @property
    def is_revoked(self) -> bool:
        """[FR-03] True once `revoked_at` is set, even to a time in the future.

        Citations: SPEC.md:106; SRS.md:63
        """
        return self.revoked_at is not None


@dataclass(frozen=True)
class PageKey:
    """[FR-01] Sort key of the last task on a page.

    Citations: SPEC.md:90; SRS.md:33
    """

    created_at: datetime
    id: str
