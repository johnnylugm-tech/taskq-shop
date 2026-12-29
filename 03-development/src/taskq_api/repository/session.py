"""[FR-01] [FR-03] [FR-05] Engine, request session and transaction boundary.

Citations: SPEC.md:86; SPEC.md:119; SRS.md:29; SRS.md:87; SAD.md:131
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import Engine, create_engine, literal, select
from sqlalchemy.orm import Session

from taskq_api.config import Settings
from taskq_api.repository.keys import KeyRepository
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
    """[FR-01] Owns the private session of one request.

    Citations: SPEC.md:86; SRS.md:29
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    @contextmanager
    def transaction(self) -> Iterator[Repositories]:
        """[FR-01] Commit on success, roll back on any exception.

        Citations: SPEC.md:86; SRS.md:29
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

    def ping(self) -> None:
        """[FR-03] Make one round trip to the database; raises when it is unreachable.

        Citations: SPEC.md:157
        """
        with self._session.begin():
            self._session.execute(select(literal(1)))


@contextmanager
def open_engine(settings: Settings) -> Iterator[Engine]:
    """[FR-01] [FR-03] Provide the database engine and dispose of it afterwards.

    Citations: SPEC.md:291
    """
    engine = create_engine(settings.db_url)
    try:
        yield engine
    finally:
        engine.dispose()


@contextmanager
def open_unit_of_work(engine: Engine) -> Iterator[UnitOfWork]:
    """[FR-01] Provide a unit of work and close its session afterwards.

    Citations: SPEC.md:86; SRS.md:29
    """
    with Session(engine) as session:
        yield UnitOfWork(session)
