"""[FR-03] Health endpoints, which need no API key.

Citations: SPEC.md:107; SPEC.md:156-157; SRS.md:64
"""

from fastapi import APIRouter

from taskq_api.api.deps import RequestUnitOfWork
from taskq_api.service.dbcall import run_blocking
from taskq_api.service.health import check_ready

router = APIRouter(tags=["health"])


@router.get(
    "/healthz",
    summary="Check liveness",
    description="Return 200 while the process is alive. No API key is needed.",
)
async def healthz() -> dict[str, str]:
    """[FR-03] Report that the process is alive.

    Citations: SPEC.md:107; SPEC.md:156; SRS.md:64
    """
    return {"status": "ok"}


@router.get(
    "/readyz",
    summary="Check readiness",
    description="Return 200 while the database can be reached. No API key is needed.",
)
async def readyz(uow: RequestUnitOfWork) -> dict[str, str]:
    """[FR-03] Report that the service can reach its database.

    Citations: SPEC.md:107; SPEC.md:157; SRS.md:64
    """
    await run_blocking(check_ready, uow)
    return {"status": "ok"}
