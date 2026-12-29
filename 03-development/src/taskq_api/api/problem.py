"""[FR-01] [FR-05] Render errors as RFC 7807 problem documents.

Citations: SPEC.md:88-89; SPEC.md:337-342; SRS.md:30-32; SRS.md:86
"""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from taskq_api.errors import AppError, ValidationFailedError


def _render(request: Request, error: AppError) -> JSONResponse:
    """[FR-01] [FR-05] Build the problem response of a domain error, with its headers.

    Citations: SPEC.md:337-342; SRS.md:86
    """
    return JSONResponse(
        status_code=error.status,
        media_type="application/problem+json",
        headers=error.headers,
        content={
            "type": error.type,
            "title": error.title,
            "status": error.status,
            "detail": error.detail,
            "instance": request.url.path,
        },
    )


def install_error_handlers(app: FastAPI) -> None:
    """[FR-01] Register the handlers for domain and request-validation errors.

    Citations: SPEC.md:88-89; SRS.md:30-32
    """

    @app.exception_handler(AppError)
    async def _app_error(request: Request, error: AppError) -> JSONResponse:
        return _render(request, error)

    @app.exception_handler(RequestValidationError)
    async def _invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        # The original error quotes client input, so it is not passed on.
        return _render(request, ValidationFailedError("The request is not valid."))
