# pragma: no error-handling - renders errors that were already raised
"""[FR-01] [FR-05] [FR-10] Render errors as RFC 7807 problem documents.

Citations: SPEC.md:88-89; SPEC.md:164-168; SPEC.md:337-344; SRS.md:30-32; SRS.md:86;
SRS.md:159-163; SAD.md:102
"""

from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException
from starlette.types import Scope

from taskq_api.errors import (
    AppError,
    MethodNotAllowedError,
    NotFoundError,
    ValidationFailedError,
)
from taskq_api.models.correlation import correlation_id
from taskq_api.models.redaction import redact

# The statuses the framework itself answers with. SPEC.md 7 has no 400, so a body that
# cannot be read is a validation failure.
FRAMEWORK_ERRORS: dict[int, tuple[type[AppError], str]] = {
    400: (ValidationFailedError, "The request body cannot be read."),
    404: (NotFoundError, "The requested path does not exist."),
    405: (MethodNotAllowedError, "The path does not support this method."),
}


def request_path(scope: Scope) -> str:
    """[FR-10] Return the path of the request, percent-encoded so that it is a safe URI.

    Citations: SPEC.md:165; SRS.md:160
    """
    return quote(scope["path"])


def render_problem(scope: Scope, error: AppError) -> JSONResponse:
    """[FR-01] [FR-05] [FR-10] [NFR-04] Build the problem response of an error, with its headers.

    Citations: SPEC.md:164-168; SPEC.md:337-344; SRS.md:86; SRS.md:159-163
    """
    return JSONResponse(
        status_code=error.status,
        media_type="application/problem+json",
        headers=error.headers,
        content={
            "type": error.type,
            "title": error.title,
            "status": error.status,
            "detail": redact(error.detail),
            "instance": redact(request_path(scope)),
            "correlation_id": correlation_id.get(),
        },
    )


def install_error_handlers(app: FastAPI) -> None:
    """[FR-01] [FR-10] Register the handlers for domain, validation and framework errors.

    Unexpected exceptions are left to the middleware.

    Citations: SPEC.md:88-89; SPEC.md:164; SRS.md:30-32; SRS.md:159; SAD.md:102
    """

    @app.exception_handler(AppError)
    async def _app_error(request: Request, error: AppError) -> JSONResponse:
        return render_problem(request.scope, error)

    @app.exception_handler(RequestValidationError)
    async def _invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        # The original error quotes client input, so it is not passed on.
        return render_problem(request.scope, ValidationFailedError("The request is not valid."))

    @app.exception_handler(HTTPException)
    async def _framework_error(request: Request, error: HTTPException) -> JSONResponse:
        error_class, detail = FRAMEWORK_ERRORS[error.status_code]
        return render_problem(request.scope, error_class(detail, error.headers))
