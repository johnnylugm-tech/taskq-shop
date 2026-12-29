"""[FR-01] Request dependencies and the database lifespan.

Citations: SPEC.md:83-86; SPEC.md:291
"""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Request

from taskq_api.config import load_settings
from taskq_api.repository.session import UnitOfWork, build_engine, open_unit_of_work


@asynccontextmanager
async def database_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """[FR-01] Hold the database engine while the application runs.

    Citations: SPEC.md:291
    """
    engine = build_engine(load_settings())
    app.state.engine = engine
    try:
        yield
    finally:
        engine.dispose()


def unit_of_work(request: Request) -> Iterator[UnitOfWork]:
    """[FR-01] Give the request its own unit of work.

    Citations: SPEC.md:86; SRS.md:29
    """
    with open_unit_of_work(request.app.state.engine) as uow:
        yield uow


RequestUnitOfWork = Annotated[UnitOfWork, Depends(unit_of_work)]
