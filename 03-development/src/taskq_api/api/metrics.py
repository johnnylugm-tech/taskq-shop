"""[FR-04] Metrics endpoint, reserved for admin keys.

Only the route and its scope exist so far; FR-09 adds the figures.

Citations: SPEC.md:112; SPEC.md:158
"""

from fastapi import APIRouter, Security

from taskq_api.api.deps import guard
from taskq_api.models.records import Scope

router = APIRouter(prefix="/v1/metrics", tags=["metrics"])


@router.get(
    "",
    summary="Get service metrics",
    description="Reserved for admin keys. The metrics are not reported yet, so the body is empty.",
    dependencies=[Security(guard, scopes=[Scope.ADMIN])],
)
async def get_metrics() -> dict[str, int]:
    """[FR-04] Answer an admin key; the content belongs to FR-09.

    Citations: SPEC.md:158
    """
    return {}
