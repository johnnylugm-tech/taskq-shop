# pragma: no error-handling - database errors roll back in UnitOfWork.transaction and are answered by the middleware
"""[FR-03] API key queries.

Citations: SPEC.md:104; SPEC.md:309; SRS.md:60
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from taskq_api.models.records import ApiKey, Scope
from taskq_api.repository.orm import ApiKeyRow


def _to_record(row: ApiKeyRow) -> ApiKey:
    """[FR-03] Detach a row from the session.

    Citations: SPEC.md:309
    """
    return ApiKey(
        id=row.id,
        key_hash=row.key_hash,
        scope=Scope(row.scope),
        created_at=row.created_at,
        revoked_at=row.revoked_at,
    )


class KeyRepository:
    """[FR-03] Reads and writes API keys inside the caller's transaction.

    Citations: SPEC.md:104; SPEC.md:309
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, key: ApiKey) -> None:
        """[FR-03] Insert a key at once, so that rows referring to it can follow.

        Citations: SPEC.md:104-105; SRS.md:60
        """
        self._session.add(
            ApiKeyRow(
                id=key.id,
                key_hash=key.key_hash,
                scope=key.scope.value,
                created_at=key.created_at,
                revoked_at=key.revoked_at,
            )
        )
        self._session.flush()

    def find_by_hash(self, key_hash: str) -> ApiKey | None:
        """[FR-03] Return the key with this hash, revoked or not, or None.

        Citations: SPEC.md:104; SPEC.md:106; SRS.md:63
        """
        row = self._session.scalars(
            select(ApiKeyRow).where(ApiKeyRow.key_hash == key_hash)
        ).one_or_none()
        return None if row is None else _to_record(row)
