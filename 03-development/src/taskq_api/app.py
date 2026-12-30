# pragma: no error-handling - a failure here has to stop the start-up
"""[FR-01] [FR-02] [FR-03] [FR-04] [FR-08] [FR-09] [FR-10] Application factory and ASGI entry point.

Citations: SPEC.md:54; SPEC.md:79-99; SPEC.md:147; SPEC.md:299-300; SAD.md:82
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from taskq_api.api import health, metrics, runs, tasks
from taskq_api.api.deps import API_KEY_HEADER, resources_lifespan
from taskq_api.api.middleware import CorrelationMiddleware, ProblemCORSMiddleware
from taskq_api.api.problem import install_error_handlers
from taskq_api.config import load_cors_origins, load_settings
from taskq_api.logging_setup import configure_logging


@asynccontextmanager
async def _lifespan(application: FastAPI) -> AsyncIterator[None]:
    """[FR-09] Read the settings once, configure logging, then hold the resources.

    Citations: SPEC.md:299-300; SRS.md:150; SAD.md:82
    """
    settings = load_settings()
    configure_logging(settings)
    async with resources_lifespan(application, settings):
        yield


def create_app() -> FastAPI:
    """[FR-01] [FR-02] [FR-08] [FR-10] [NFR-02] Build the application.

    Its lifespan reads the settings and starts the runner, and drains it on shutdown.
    Slash redirects are off: a redirect is an answer without a problem document.

    Citations: SPEC.md:79-99; SPEC.md:147; SPEC.md:164; SPEC.md:291; SRS.md:159
    """
    application = FastAPI(title="taskq-api", lifespan=_lifespan, redirect_slashes=False)
    application.add_middleware(
        ProblemCORSMiddleware,
        allow_origins=load_cors_origins(),
        allow_methods=("GET", "POST", "DELETE"),
        allow_headers=(API_KEY_HEADER.model.name,),
    )
    # Added last, so it wraps CORS and a rejected preflight also has a correlation id.
    application.add_middleware(CorrelationMiddleware)
    install_error_handlers(application)
    application.include_router(tasks.router)
    application.include_router(runs.router)
    application.include_router(metrics.router)
    application.include_router(health.router)
    return application


app = create_app()
