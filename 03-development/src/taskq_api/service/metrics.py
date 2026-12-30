# pragma: no error-handling - database errors roll back in UnitOfWork.transaction and are answered by the middleware
"""[FR-09] Service metrics, computed from the stored data.

Citations: SPEC.md:158; SRS.md:148; SAD.md:122
"""

from collections.abc import Sequence

from taskq_api.models.records import LatencyQuantiles, ServiceMetrics, TaskStatus
from taskq_api.repository.session import UnitOfWork


def percentile(ordered: Sequence[int], percent: int) -> int | None:
    """[FR-09] Return the nearest-rank percentile of ascending values, or None without any.

    `percent` is from 1 to 100. The result is always one of the values.

    Citations: SPEC.md:158; SRS.md:148
    """
    if not ordered:
        return None
    # Integer arithmetic: the rank is percent/100 of the number of values, rounded up.
    rank = (percent * len(ordered) + 99) // 100
    return ordered[rank - 1]


def collect_metrics(uow: UnitOfWork) -> ServiceMetrics:
    """[FR-09] Read the task counts, run latency and rate-limit rejections.

    Citations: SPEC.md:158; SRS.md:148; SAD.md:122
    """
    with uow.transaction() as repositories:
        counts = repositories.tasks.count_by_status()
        durations = repositories.results.list_durations_ascending()
        rejections = repositories.rate_buckets.total_rejections()
    return ServiceMetrics(
        tasks={status: counts.get(status, 0) for status in TaskStatus},
        latency_ms=LatencyQuantiles(
            p50=percentile(durations, 50),
            p95=percentile(durations, 95),
            p99=percentile(durations, 99),
        ),
        rate_limit_rejections=rejections,
    )
