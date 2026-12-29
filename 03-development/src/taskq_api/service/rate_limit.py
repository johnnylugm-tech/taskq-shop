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


def consume(uow: UnitOfWork, key_id: str, burst: int, rate_per_sec: float) -> None:
    """[FR-05] Take one token from the bucket of the key, or raise RateLimitedError.

    The bucket is read and updated in one locked transaction. The error is raised after
    that transaction commits, so the rejection stays counted.

    Citations: SPEC.md:117-120; SRS.md:85-87; SAD.md:264-267
    """
    with uow.locked_transaction() as repositories:
        bucket = repositories.rate_buckets.get_for_update(key_id)
        # Read the clock under the lock. It may still be behind the worker that wrote last;
        # time then stands still, so no interval is credited twice.
        now = max(datetime.now(timezone.utc), bucket.updated_at)
        elapsed_s = (now - bucket.updated_at).total_seconds()
        tokens = refill(bucket.tokens, elapsed_s, rate_per_sec, burst)
        allowed = tokens >= 1
        if allowed:
            changed = replace(bucket, tokens=tokens - 1, updated_at=now)
        else:
            changed = replace(
                bucket, tokens=tokens, updated_at=now, rejected_total=bucket.rejected_total + 1
            )
        repositories.rate_buckets.update(changed)
    if not allowed:
        raise RateLimitedError(retry_after_s=math.ceil((1 - tokens) / rate_per_sec))
