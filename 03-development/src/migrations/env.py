# pragma: no error-handling - a failed revision has to raise so that Alembic rolls it back
"""[FR-07] Alembic environment: runs the revisions online, or prints them as SQL offline.

Each revision has a transaction of its own, so a failed one leaves the previous one in place.

Citations: SPEC.md:140-143; SPEC.md:204; SAD.md:157-160
"""

from sqlite3 import Connection as SQLiteConnection
from typing import Any

from alembic import context
from sqlalchemy import Connection, event

from taskq_api.config import load_settings
from taskq_api.repository.session import open_engine


def _disable_implicit_transactions(dbapi_connection: SQLiteConnection, _record: object) -> None:
    """[FR-07] Stop the sqlite3 module from running DDL outside a transaction.

    Citations: SPEC.md:204; SAD.md:159-160
    """
    dbapi_connection.isolation_level = None


def _begin(connection: Connection) -> None:
    """[FR-07] Open the transaction that the sqlite3 module no longer opens.

    Citations: SPEC.md:204; SAD.md:159-160
    """
    connection.exec_driver_sql("BEGIN")


def _run_revisions(**options: Any) -> None:
    """[FR-07] Run the requested revisions, each in a transaction of its own.

    Citations: SPEC.md:140; SAD.md:159-160
    """
    context.configure(transactional_ddl=True, transaction_per_migration=True, **options)
    with context.begin_transaction():
        context.run_migrations()


def _run_offline() -> None:
    """[FR-07] Print the SQL, with literal values, without connecting to the database.

    Citations: SPEC.md:143; SRS.md:122
    """
    _run_revisions(
        url=load_settings().db_url,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )


def _run_online() -> None:
    """[FR-07] Migrate the configured database.

    Citations: SPEC.md:140; SPEC.md:204; SAD.md:159-160
    """
    with open_engine(load_settings()) as engine:
        if engine.dialect.name == "sqlite":
            event.listen(engine, "connect", _disable_implicit_transactions)
            event.listen(engine, "begin", _begin)
        with engine.connect() as connection:
            _run_revisions(connection=connection)


if context.is_offline_mode():
    _run_offline()
else:
    _run_online()
