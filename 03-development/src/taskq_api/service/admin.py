"""[FR-03] Management operations behind the command line.

Citations: SPEC.md:105; SRS.md:62; SAD.md:124
"""

import secrets
import uuid
from datetime import datetime, timezone

from taskq_api.config import Settings
from taskq_api.models.records import ApiKey, Scope
from taskq_api.repository.session import build_engine, open_unit_of_work
from taskq_api.service.auth import hash_key

KEY_BYTES = 32


def create_key(settings: Settings, scope: Scope) -> str:
    """[FR-03] Store a new key and return its plaintext, which exists nowhere else.

    The rate bucket of the key is added together with the rate limit (FR-05).

    Citations: SPEC.md:104-105; SRS.md:60; SRS.md:62
    """
    plaintext = secrets.token_urlsafe(KEY_BYTES)
    key = ApiKey(
        id=str(uuid.uuid4()),
        key_hash=hash_key(plaintext),
        scope=scope,
        created_at=datetime.now(timezone.utc),
        revoked_at=None,
    )
    engine = build_engine(settings)
    try:
        with open_unit_of_work(engine) as uow, uow.transaction() as repositories:
            repositories.keys.add(key)
    finally:
        engine.dispose()
    return plaintext
