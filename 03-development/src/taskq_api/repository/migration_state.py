# pragma: no error-handling - errors go to the caller: readiness reports them, the CLI exits non-zero
"""[FR-07] [FR-09] Schema revision of the database, and the upgrade to the newest one.

Citations: SPEC.md:54; SPEC.md:140; SRS.md:124; SAD.md:137
"""

from pathlib import Path

import migrations
from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine


def _alembic_config() -> Config:
    """[FR-07] Locate the revisions through their package, whatever the working directory.

    Citations: SPEC.md:54; SAD.md:137
    """
    location = str(Path(migrations.__file__).parent)
    config = Config()
    config.set_main_option("script_location", location.replace("%", "%%"))
    return config


def revision_on(connection: Connection) -> str | None:
    """[FR-07] [FR-09] Return the revision seen by this connection, or None without one.

    Citations: SPEC.md:140; SPEC.md:157; SAD.md:137
    """
    return MigrationContext.configure(connection).get_current_revision()


def current_revision(engine: Engine) -> str | None:
    """[FR-07] Return the revision of the database, or None before the first migration.

    Citations: SPEC.md:140; SAD.md:137
    """
    with engine.connect() as connection:
        return revision_on(connection)


def head_revision() -> str:
    """[FR-07] Return the newest revision that this code provides.

    Citations: SPEC.md:140; SAD.md:137
    """
    [head] = ScriptDirectory.from_config(_alembic_config()).get_heads()
    return head


def upgrade_to_head() -> None:
    """[FR-07] Upgrade the database named by TASKQ_DB_URL, which `migrations/env.py` reads.

    Citations: SPEC.md:54; SPEC.md:140; SRS.md:124; SAD.md:137
    """
    command.upgrade(_alembic_config(), "head")
