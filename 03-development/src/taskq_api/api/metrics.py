# pragma: no error-handling - route handlers only; errors are answered by the middleware and the problem handlers
"""[FR-04] [FR-09] Metrics endpoint, reserved for admin keys.

Citations: SPEC.md:112; SPEC.md:158; SRS.md:148
"""

from fastapi import APIRouter

from taskq_api.api.deps import RequestUnitOfWork, requires
from taskq_api.api.schemas import MetricsOut
from taskq_api.models.records import Scope
from taskq_api.service.dbcall import run_blocking
from taskq_api.service.metrics import collect_metrics

router = APIRouter(prefix="/v1/metrics", tags=["metrics"])


@router.get(
    "",
    summary="Get service metrics",
    description="Return the number of tasks by status, the p50, p95 and p99 run latency in "
    "milliseconds, and the number of rate-limited requests. Reserved for admin keys.",
    dependencies=[requires(Scope.ADMIN)],
)
async def get_metrics(uow: RequestUnitOfWork) -> MetricsOut:
    """[FR-04] [FR-09] Return the metrics to an admin key.

    Citations: SPEC.md:158; SRS.md:148
    """
    return MetricsOut.model_validate(await run_blocking(collect_metrics, uow))
