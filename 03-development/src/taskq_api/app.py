"""[FR-01] Application factory and the ASGI entry point.

Citations: SPEC.md:79-91
"""

from fastapi import FastAPI

from taskq_api.api import tasks
from taskq_api.api.deps import database_lifespan
from taskq_api.api.problem import install_error_handlers


def create_app() -> FastAPI:
    """[FR-01] Build the application; settings are read when its lifespan starts.

    Citations: SPEC.md:79-91; SPEC.md:291
    """
    application = FastAPI(title="taskq-api", lifespan=database_lifespan)
    install_error_handlers(application)
    application.include_router(tasks.router)
    return application


app = create_app()
