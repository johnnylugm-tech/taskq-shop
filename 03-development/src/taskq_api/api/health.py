# pragma: no error-handling - route handlers only; errors are answered by the middleware and the problem handlers
"""[FR-03] [FR-09] Health endpoints, which need no API key.

Citations: SPEC.md:107; SPEC.md:156-160; SRS.md:64; SRS.md:144-147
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
    """[FR-03] [FR-09] Report that the process is alive.

    Citations: SPEC.md:107; SPEC.md:156; SRS.md:64; SRS.md:144
    """
    return {"status": "ok"}


@router.get(
    "/readyz",
    summary="Check readiness",
    description="Return 200 while the database can be reached and its schema is at the newest "
    "migration, otherwise 503 naming the check that failed. No API key is needed.",
)
async def readyz(uow: RequestUnitOfWork) -> dict[str, str]:
    """[FR-03] [FR-09] Report that the service can work with its database.

    Citations: SPEC.md:107; SPEC.md:157; SPEC.md:160; SRS.md:64; SRS.md:145-147
    """
    await run_blocking(check_ready, uow)
    return {"status": "ok"}
