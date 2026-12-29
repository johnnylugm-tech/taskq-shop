"""[FR-01] [FR-03] [FR-05] [FR-06] [FR-09] Engine, request session and transaction boundary.

Citations: SPEC.md:86; SPEC.md:119; SPEC.md:124-128; SPEC.md:157; SRS.md:29; SRS.md:87;
SAD.md:131
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from taskq_api.config import Settings
from taskq_api.errors import NotReadyError
from taskq_api.repository.keys import KeyRepository
from taskq_api.repository.migration_state import revision_on
from taskq_api.repository.rate_buckets import RateBucketRepository
from taskq_api.repository.results import ResultRepository
from taskq_api.repository.tasks import TaskRepository


@dataclass(frozen=True)
class Repositories:
    """[FR-01] Repositories bound to one open transaction.

    Citations: SPEC.md:86
    """

    tasks: TaskRepository
    results: ResultRepository
    keys: KeyRepository
    rate_buckets: RateBucketRepository


class UnitOfWork:
    """[FR-01] [FR-06] Owns the private session of one request.

    Citations: SPEC.md:86; SPEC.md:124-125; SRS.md:29
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    @contextmanager
    def transaction(self) -> Iterator[Repositories]:
        """[FR-01] [FR-06] Commit on success, roll back on any exception.

        Citations: SPEC.md:86; SPEC.md:125; SRS.md:29
        """
        with self._session.begin():
            yield Repositories(
                tasks=TaskRepository(self._session),
                results=ResultRepository(self._session),
                keys=KeyRepository(self._session),
                rate_buckets=RateBucketRepository(self._session),
            )

    @contextmanager
    def locked_transaction(self) -> Iterator[Repositories]:
        """[FR-05] Like `transaction`, for a locked read followed by an update.

        SQLite has no row locks, so there the write lock is taken before the first read.
        Other databases lock the rows that are selected FOR UPDATE.

        Citations: SPEC.md:119; SRS.md:87; SAD.md:266-267
        """
        with self.transaction() as repositories:
            connection = self._session.connection()
            if connection.dialect.name == "sqlite":
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            yield repositories

    def schema_revision(self) -> str | None:
        """[FR-03] [FR-09] Return the schema revision, or None before the first migration.

        Raises NotReadyError when the database cannot be used. There is one attempt only,
        and the detail leaves out the driver's message, which can quote the address.

        Citations: SPEC.md:157; SPEC.md:202; SPEC.md:211; SRS.md:146
        """
        try:
            with self._session.begin():
                return revision_on(self._session.connection())
        except SQLAlchemyError as error:
            raise NotReadyError("The database is not available.") from error


@contextmanager
def open_engine(settings: Settings) -> Iterator[Engine]:
    """[FR-01] [FR-03] [FR-06] Provide the database engine and dispose of it afterwards.

    Pooled connections are tested before use, so a broken one is replaced unnoticed.

    Citations: SPEC.md:128; SPEC.md:291-292; SRS.md:102-103
    """
    engine = create_engine(
        settings.db_url, pool_size=settings.db_pool_size, pool_pre_ping=True
    )
    try:
        yield engine
    finally:
        engine.dispose()


@contextmanager
def open_unit_of_work(engine: Engine) -> Iterator[UnitOfWork]:
    """[FR-01] [FR-06] Provide a unit of work and close its session afterwards.

    Citations: SPEC.md:86; SPEC.md:125; SRS.md:29
    """
    with Session(engine) as session:
        yield UnitOfWork(session)
