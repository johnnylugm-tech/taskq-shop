"""[FR-01] [FR-02] [FR-03] Request dependencies and the lifespan of the shared resources.

Citations: SPEC.md:83-86; SPEC.md:95-96; SPEC.md:103; SPEC.md:291
"""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from functools import partial
from typing import Annotated

from fastapi import Depends, FastAPI, Request, Security
from fastapi.security import APIKeyHeader

from taskq_api.config import load_settings
from taskq_api.models.records import ApiKey
from taskq_api.repository.session import UnitOfWork, open_engine, open_unit_of_work
from taskq_api.service.auth import authenticate
from taskq_api.service.dbcall import run_blocking
from taskq_api.service.runner import Runner

# auto_error is off so that `guard` renders a missing key as problem+json.
API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)


@asynccontextmanager
async def resources_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """[FR-01] [FR-02] Hold the database engine and the runner while the application runs.

    Citations: SPEC.md:291; SPEC.md:293
    """
    settings = load_settings()
    with open_engine(settings) as engine:
        runner = Runner(partial(open_unit_of_work, engine), settings.task_timeout)
        app.state.engine = engine
        app.state.runner = runner
        try:
            yield
        finally:
            await runner.stop()


def unit_of_work(request: Request) -> Iterator[UnitOfWork]:
    """[FR-01] Give the request its own unit of work.

    Citations: SPEC.md:86; SRS.md:29
    """
    with open_unit_of_work(request.app.state.engine) as uow:
        yield uow


def current_runner(request: Request) -> Runner:
    """[FR-02] Return the runner of this application.

    Citations: SPEC.md:95
    """
    return request.app.state.runner


RequestUnitOfWork = Annotated[UnitOfWork, Depends(unit_of_work)]
AppRunner = Annotated[Runner, Depends(current_runner)]


async def guard(
    uow: RequestUnitOfWork, presented: Annotated[str | None, Security(API_KEY_HEADER)]
) -> ApiKey:
    """[FR-03] Authenticate the request; every `/v1` router depends on this.

    The scope check (FR-04) and the rate limit (FR-05) are added here.

    Citations: SPEC.md:103; SRS.md:59; SAD.md:96
    """
    return await run_blocking(authenticate, uow, presented)
