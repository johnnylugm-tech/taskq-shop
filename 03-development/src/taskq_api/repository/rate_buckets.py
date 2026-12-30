# pragma: no error-handling - database errors roll back in UnitOfWork.transaction and are answered by the middleware
"""[FR-05] [FR-09] Rate bucket queries.

Citations: SPEC.md:119; SPEC.md:158; SPEC.md:313; SRS.md:87; SAD.md:136
"""

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from taskq_api.models.records import Bucket
from taskq_api.repository.orm import RateBucketRow


def _to_record(row: RateBucketRow) -> Bucket:
    """[FR-05] Detach a row from the session.

    Citations: SPEC.md:313
    """
    return Bucket(
        key_id=row.key_id,
        tokens=row.tokens,
        updated_at=row.updated_at,
        rejected_total=row.rejected_total,
    )


class RateBucketRepository:
    """[FR-05] Reads and writes rate buckets inside the caller's transaction.

    Citations: SPEC.md:119; SPEC.md:313
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, bucket: Bucket) -> None:
        """[FR-05] Insert the bucket of a key that is already stored.

        Citations: SPEC.md:313; SAD.md:268
        """
        self._session.add(
            RateBucketRow(
                key_id=bucket.key_id,
                tokens=bucket.tokens,
                updated_at=bucket.updated_at,
                rejected_total=bucket.rejected_total,
            )
        )

    def get_for_update(self, key_id: str) -> Bucket:
        """[FR-05] Lock and return the bucket of the key.

        SQLite ignores FOR UPDATE, so call this inside `UnitOfWork.locked_transaction`.

        Citations: SPEC.md:119; SRS.md:87; SAD.md:266-267
        """
        row = self._session.scalars(
            select(RateBucketRow).where(RateBucketRow.key_id == key_id).with_for_update()
        ).one()
        return _to_record(row)

    def update(self, bucket: Bucket) -> None:
        """[FR-05] Store the new state of a locked bucket.

        Citations: SPEC.md:119; SRS.md:87; SAD.md:40
        """
        self._session.execute(
            update(RateBucketRow)
            .where(RateBucketRow.key_id == bucket.key_id)
            .values(
                tokens=bucket.tokens,
                updated_at=bucket.updated_at,
                rejected_total=bucket.rejected_total,
            )
        )

    def total_rejections(self) -> int:
        """[FR-09] Return the number of rejected requests of all keys together.

        Citations: SPEC.md:158; SRS.md:148; SAD.md:40
        """
        query = select(func.coalesce(func.sum(RateBucketRow.rejected_total), 0))
        return self._session.scalars(query).one()
