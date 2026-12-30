# pragma: no error-handling - database errors roll back in UnitOfWork.transaction and are answered by the middleware
"""[FR-05] Token bucket that limits the requests of each API key.

Citations: SPEC.md:117-120; SRS.md:85-87; SAD.md:117
"""

import math
from dataclasses import replace
from datetime import datetime, timezone

from taskq_api.errors import RateLimitedError
from taskq_api.models.records import Bucket
from taskq_api.repository.session import UnitOfWork


def full_bucket(key_id: str, burst: int) -> Bucket:
    """[FR-05] Return the bucket a new key starts with.

    Citations: SPEC.md:117; SRS.md:85; SAD.md:268
    """
    return Bucket(
        key_id=key_id,
        tokens=float(burst),
        updated_at=datetime.now(timezone.utc),
        rejected_total=0,
    )


def refill(tokens_now: float, elapsed_s: float, rate_per_sec: float, capacity: int) -> float:
    """[FR-05] Return the tokens after `elapsed_s` seconds, never more than the capacity.

    Citations: SPEC.md:117; SRS.md:85
    """
    return min(float(capacity), tokens_now + elapsed_s * rate_per_sec)


def _refilled_now(bucket: Bucket, burst: int, rate_per_sec: float) -> Bucket:
    """[FR-05] Return the locked bucket with the tokens it has regained up to now.

    Citations: SPEC.md:117; SRS.md:85; SRS.md:87
    """
    # The clock may be behind the worker that wrote last; time then stands still, so no
    # interval is credited twice.
    now = max(datetime.now(timezone.utc), bucket.updated_at)
    elapsed_s = (now - bucket.updated_at).total_seconds()
    tokens = refill(bucket.tokens, elapsed_s, rate_per_sec, burst)
    return replace(bucket, tokens=tokens, updated_at=now)


def consume(uow: UnitOfWork, key_id: str, burst: int, rate_per_sec: float) -> None:
    """[FR-05] Take one token from the bucket of the key, or raise RateLimitedError.

    The bucket is read and updated in one locked transaction. The error is raised after
    that transaction commits, so the rejection stays counted.

    Citations: SPEC.md:117-120; SRS.md:85-87; SAD.md:264-267
    """
    with uow.locked_transaction() as repositories:
        stored = repositories.rate_buckets.get_for_update(key_id)
        # The clock is read under the lock, so waiting for the lock counts as elapsed time.
        bucket = _refilled_now(stored, burst, rate_per_sec)
        allowed = bucket.tokens >= 1
        if allowed:
            changed = replace(bucket, tokens=bucket.tokens - 1)
        else:
            changed = replace(bucket, rejected_total=bucket.rejected_total + 1)
        repositories.rate_buckets.update(changed)
    if not allowed:
        raise RateLimitedError(retry_after_s=math.ceil((1 - bucket.tokens) / rate_per_sec))
