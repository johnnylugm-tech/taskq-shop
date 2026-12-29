"""[FR-01] [FR-02] [FR-03] [FR-04] [FR-08] Application factory and the ASGI entry point.

Citations: SPEC.md:79-99; SPEC.md:147
"""

from fastapi import FastAPI

from taskq_api.api import health, metrics, runs, tasks
from taskq_api.api.deps import resources_lifespan
from taskq_api.api.problem import install_error_handlers


def create_app() -> FastAPI:
    """[FR-01] [FR-02] [FR-08] Build the application.

    Its lifespan reads the settings and starts the runner, and drains it on shutdown.

    Citations: SPEC.md:79-99; SPEC.md:147; SPEC.md:291
    """
    application = FastAPI(title="taskq-api", lifespan=resources_lifespan)
    install_error_handlers(application)
    application.include_router(tasks.router)
    application.include_router(runs.router)
    application.include_router(metrics.router)
    application.include_router(health.router)
    return application


app = create_app()
