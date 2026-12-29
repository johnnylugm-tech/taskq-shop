"""[FR-01] [FR-03] [FR-04] Domain errors carrying their HTTP status and problem type.

Citations: SPEC.md:337-341; SRS.md:30-35
"""


class AppError(Exception):
    """[FR-01] Base domain error; `detail` must be safe to show to a client.

    Citations: SPEC.md:337-341
    """

    status = 500
    type = "/errors/internal"
    title = "Internal server error"

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class ValidationFailedError(AppError):
    """[FR-01] The request breaks a validation rule.

    Citations: SPEC.md:337; SRS.md:30
    """

    status = 422
    type = "/errors/validation"
    title = "Validation failed"


class UnauthenticatedError(AppError):
    """[FR-03] The request carries no valid API key.

    Citations: SPEC.md:338; SRS.md:59
    """

    status = 401
    type = "/errors/unauthenticated"
    title = "Unauthenticated"


class ForbiddenError(AppError):
    """[FR-04] The API key does not carry the scope the endpoint requires.

    Citations: SPEC.md:339; SPEC.md:112
    """

    status = 403
    type = "/errors/forbidden"
    title = "Forbidden"


class NotFoundError(AppError):
    """[FR-01] The requested task does not exist.

    Citations: SPEC.md:340; SRS.md:32
    """

    status = 404
    type = "/errors/not-found"
    title = "Not found"


class ConflictError(AppError):
    """[FR-01] The request conflicts with the current state of a task.

    Citations: SPEC.md:341; SRS.md:31; SRS.md:35
    """

    status = 409
    type = "/errors/conflict"
    title = "Conflict"
