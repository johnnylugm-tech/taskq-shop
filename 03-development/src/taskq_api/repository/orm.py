# pragma: no error-handling - data and type declarations only
"""[FR-01] Declarative tables used by the task API.

Citations: SPEC.md:308-313
"""

from datetime import datetime, timezone

from sqlalchemy import DateTime, Dialect, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


class UtcDateTime(TypeDecorator[datetime]):
    """[FR-01] Aware datetime stored as naive UTC, equal on SQLite and PostgreSQL.

    Citations: SPEC.md:308
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        """[FR-01] Convert to naive UTC for storage.

        Citations: SPEC.md:308
        """
        return value and value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        """[FR-01] Mark a stored value as UTC.

        Citations: SPEC.md:308
        """
        return value and value.replace(tzinfo=timezone.utc)


class Base(DeclarativeBase):
    """[FR-01] [FR-06] Declarative base of the one model set for SQLite and PostgreSQL.

    Citations: SPEC.md:308-313; SRS.md:104
    """


class TaskRow(Base):
    """[FR-01] Table `tasks`; the unique name index admits any number of NULLs.

    Citations: SPEC.md:308; SRS.md:31; SRS.md:33
    """

    __tablename__ = "tasks"
    __table_args__ = (
        Index("ix_tasks_created_at_id", "created_at", "id"),
        Index("ix_tasks_status_created_at_id", "status", "created_at", "id"),
        Index("uq_tasks_name", "name", unique=True),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    command: Mapped[str] = mapped_column(Text)
    name: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)


class TaskResultRow(Base):
    """[FR-01] Table `task_results`; deleted together with its task.

    Citations: SPEC.md:312; SRS.md:29
    """

    __tablename__ = "task_results"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), index=True)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    stdout_tail: Mapped[str] = mapped_column(Text)
    stderr_tail: Mapped[str] = mapped_column(Text)
    duration_ms: Mapped[int] = mapped_column(Integer)
    finished_at: Mapped[datetime] = mapped_column(UtcDateTime)


class ApiKeyRow(Base):
    """[FR-01] Table `api_keys`; holds the SHA-256 hash, never the key.

    Citations: SPEC.md:309
    """

    __tablename__ = "api_keys"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scope: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class RateBucketRow(Base):
    """[FR-01] Table `rate_buckets`, one row per API key.

    Citations: SPEC.md:313; SAD.md:40
    """

    __tablename__ = "rate_buckets"

    key_id: Mapped[str] = mapped_column(ForeignKey("api_keys.id"), primary_key=True)
    tokens: Mapped[float] = mapped_column(Float)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime)
    rejected_total: Mapped[int] = mapped_column(Integer, default=0)
