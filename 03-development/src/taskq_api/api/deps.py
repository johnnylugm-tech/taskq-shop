# pragma: no error-handling - wiring and dependencies; errors are answered by the middleware and the problem handlers
"""[FR-01] [FR-02] [FR-03] [FR-04] [FR-05] [FR-08] Request dependencies and app lifespan.

Citations: SPEC.md:83-86; SPEC.md:95-96; SPEC.md:103; SPEC.md:111-112; SPEC.md:117-120; SPEC.md:147;
SPEC.md:291
"""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from functools import partial
from typing import Annotated

from fastapi import Depends, FastAPI, Request, Security, params
from fastapi.security import APIKeyHeader, SecurityScopes

from taskq_api.config import Settings
from taskq_api.models.records import ApiKey, Scope
from taskq_api.repository.session import UnitOfWork, open_engine, open_unit_of_work
from taskq_api.service.auth import authenticate, authorize
from taskq_api.service.dbcall import run_blocking
from taskq_api.service.rate_limit import consume
from taskq_api.service.runner import Runner

# auto_error is off so that `guard` renders a missing key as problem+json.
API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)


@asynccontextmanager
async def resources_lifespan(app: FastAPI, settings: Settings) -> AsyncIterator[None]:
    """[FR-01] [FR-02] [FR-05] [FR-08] Hold the settings, engine and runner of the application.

    Leaving the lifespan drains the runner before the engine is disposed of.

    Citations: SPEC.md:147; SPEC.md:291; SPEC.md:293-297; SAD.md:291-292
    """
    with open_engine(settings) as engine:
        runner = Runner(partial(open_unit_of_work, engine), settings.task_timeout)
        app.state.settings = settings
        app.state.engine = engine
        app.state.runner = runner
        async with runner.serve(settings.max_concurrent, settings.drain_timeout):
            yield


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


def current_settings(request: Request) -> Settings:
    """[FR-05] Return the settings this application started with.

    Citations: SPEC.md:296-297; SRS.md:85
    """
    return request.app.state.settings


RequestUnitOfWork = Annotated[UnitOfWork, Depends(unit_of_work)]
AppRunner = Annotated[Runner, Depends(current_runner)]
AppSettings = Annotated[Settings, Depends(current_settings)]


async def guard(
    security_scopes: SecurityScopes,
    uow: RequestUnitOfWork,
    settings: AppSettings,
    presented: Annotated[str | None, Security(API_KEY_HEADER)],
) -> ApiKey:
    """[FR-03] [FR-04] [FR-05] Authenticate, apply the rate limit, then check the scope.

    Every `/v1` route declares this guard once, through `requires`. The decision is made
    before the handler queries any resource. The health routes have no guard and so no limit.

    Citations: SPEC.md:103; SPEC.md:111-113; SPEC.md:117-120; SPEC.md:394; SRS.md:59;
    SRS.md:73-77; SRS.md:85-88; SAD.md:96; SAD.md:264-266
    """
    key = await run_blocking(authenticate, uow, presented)
    await run_blocking(consume, uow, key.id, settings.rate_burst, settings.rate_per_sec)
    # A route that names no scope fails here instead of admitting every key.
    (required,) = security_scopes.scopes
    authorize(key, Scope(required))
    return key


def requires(scope: Scope) -> params.Security:
    """[FR-04] Return the route dependency that admits only keys whose scope includes `scope`.

    Citations: SPEC.md:112-113; SRS.md:73; SAD.md:96
    """
    return Security(guard, scopes=[scope])
