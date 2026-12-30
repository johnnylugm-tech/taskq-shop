# pragma: no error-handling - CLI commands; an error ends the process with a non-zero exit
"""[FR-03] [FR-05] [FR-06] [FR-07] [FR-09] Management operations behind the command line.

Citations: SPEC.md:54; SPEC.md:105; SRS.md:62; SRS.md:105; SRS.md:124; SRS.md:151;
SAD.md:124; SAD.md:268
"""

import secrets
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone

from taskq_api.config import Settings
from taskq_api.models.records import ApiKey, Scope
from taskq_api.repository.migration_state import head_revision, upgrade_to_head
from taskq_api.repository.session import UnitOfWork, open_engine, open_unit_of_work
from taskq_api.service.auth import hash_key
from taskq_api.service.health import check_ready
from taskq_api.service.rate_limit import full_bucket
from taskq_api.service.tasks import create_task

KEY_BYTES = 32
SAMPLE_COMMANDS = ("echo hello", "date", "sleep 1")


@contextmanager
def _command_unit_of_work(settings: Settings) -> Iterator[UnitOfWork]:
    """[FR-06] Provide a unit of work on an engine that lives for one command only.

    Citations: SPEC.md:54; SPEC.md:125; SAD.md:124
    """
    with open_engine(settings) as engine, open_unit_of_work(engine) as uow:
        yield uow


def create_key(settings: Settings, scope: Scope) -> str:
    """[FR-03] [FR-05] Store a new key and return its plaintext, which exists nowhere else.

    The key and its full rate bucket are stored in one transaction.

    Citations: SPEC.md:104-105; SRS.md:60; SRS.md:62; SRS.md:85; SAD.md:268
    """
    plaintext = secrets.token_urlsafe(KEY_BYTES)
    key = ApiKey(
        id=str(uuid.uuid4()),
        key_hash=hash_key(plaintext),
        scope=scope,
        created_at=datetime.now(timezone.utc),
        revoked_at=None,
    )
    with _command_unit_of_work(settings) as uow, uow.transaction() as repositories:
        repositories.keys.add(key)
        repositories.rate_buckets.add(full_bucket(key.id, settings.rate_burst))
    return plaintext


def seed_tasks(settings: Settings) -> int:
    """[FR-06] Insert the sample tasks, but no API key, and return how many were inserted.

    The tasks have no name, because names are unique and a second run would then fail.

    Citations: SPEC.md:54; SRS.md:105; SAD.md:124
    """
    with _command_unit_of_work(settings) as uow:
        for command in SAMPLE_COMMANDS:
            create_task(uow, command, name=None)
    return len(SAMPLE_COMMANDS)


def migrate() -> str:
    """[FR-07] Upgrade the configured database to the newest revision and return its name.

    Citations: SPEC.md:54; SPEC.md:140; SRS.md:124; SAD.md:124
    """
    upgrade_to_head()
    return head_revision()


def check_health(settings: Settings) -> None:
    """[FR-09] Apply the readiness check to the configured database; raises NotReadyError.

    Citations: SPEC.md:54; SPEC.md:157; SRS.md:151
    """
    with _command_unit_of_work(settings) as uow:
        check_ready(uow)
