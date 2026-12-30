# pragma: no error-handling - data and type declarations only
"""[FR-01] [FR-02] [FR-09] Request and response bodies of the `/v1` endpoints.

Citations: SPEC.md:83-86; SPEC.md:95-99; SPEC.md:158; SRS.md:26-28; SRS.md:45-50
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


class RunAccepted(BaseModel):
    """[FR-02] Body of the 202 answer; the run appears in the history once it ends.

    Citations: SPEC.md:95; SRS.md:45
    """

    run_id: str


class RunOut(BaseModel):
    """[FR-02] One finished run; `exit_code` is null when it hit the timeout.

    Citations: SPEC.md:98-99; SRS.md:49-50
    """

    model_config = ConfigDict(from_attributes=True)

    run_id: str
    exit_code: int | None
    stdout_tail: str
    stderr_tail: str
    duration_ms: int
    finished_at: datetime


class RunHistory(BaseModel):
    """[FR-02] All finished runs of a task, newest first.

    Citations: SPEC.md:99; SRS.md:50
    """

    items: list[RunOut]


class LatencyOut(BaseModel):
    """[FR-09] Quantiles of the run durations in ms; null while there are no runs.

    Citations: SPEC.md:158; SRS.md:148
    """

    model_config = ConfigDict(from_attributes=True)

    p50: int | None
    p95: int | None
    p99: int | None


class MetricsOut(BaseModel):
    """[FR-09] Task counts by status, run latency and the number of rate-limited requests.

    Citations: SPEC.md:158; SRS.md:148
    """

    model_config = ConfigDict(from_attributes=True)

    tasks: dict[TaskStatus, int]
    latency_ms: LatencyOut
    rate_limit_rejections: int
